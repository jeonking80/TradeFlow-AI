"""Deterministic Decimal pricing, inventory classification, and document numbering service.

All financial arithmetic strictly uses Python `decimal.Decimal` with `ROUND_HALF_UP`
and NEVER relies on floating-point math or LLM-supplied prices/markups.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.models.cases import RfqCase, RfqCaseItem
from app.models.master import ProductCache, ProductTradeMeta
from app.models.operations import SystemSetting
from app.models.procurement import SupplierQuote, SupplierQuoteItem
from app.models.trade_docs import CommercialInvoice, PurchaseOrder, Quotation

DECIMAL_2 = Decimal("0.01")
HUNDRED = Decimal("100")

DEFAULT_MARKUP_RATE = Decimal("25.00")
DEFAULT_MIN_GROSS_MARGIN_RATE = Decimal("15.00")
DEFAULT_QUOTATION_VALIDITY_DAYS = 30
DEFAULT_INSPECTION_SHIPPING_BUFFER_DAYS = 7
DEFAULT_SUPPLIER_QUOTE_DUE_DAYS = 5


def q2(value: Decimal | str | int) -> Decimal:
    """Quantize a numeric value to 2 decimal places using ROUND_HALF_UP."""
    if isinstance(value, float):
        dec = Decimal(str(value))
    elif isinstance(value, Decimal):
        dec = value
    else:
        dec = Decimal(str(value))
    return dec.quantize(DECIMAL_2, rounding=ROUND_HALF_UP)


def format_money(value: Decimal | str | int) -> str:
    """Format a Decimal/numeric value as a fixed 2-decimal string (e.g. '3800.00')."""
    return f"{q2(value):.2f}"


def format_money_optional(value: Decimal | str | int | None) -> str | None:
    """Format an optional Decimal/numeric value as a fixed 2-decimal string."""
    if value is None:
        return None
    return format_money(value)


def parse_decimal_strict(value: Any, *, field_name: str) -> Decimal:
    """Parse a string/int/Decimal/float JSON input into a quantized Decimal."""
    if isinstance(value, bool) or value is None:
        raise ValidationError(
            f"Field '{field_name}' must be a valid decimal value.",
            status_code=422,
            details={"field": field_name},
        )
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(
            f"Field '{field_name}' is not a valid decimal number.",
            status_code=422,
            details={"field": field_name, "value": str(value)},
        ) from exc
    if not dec.is_finite():
        raise ValidationError(
            f"Field '{field_name}' must be a finite decimal number.",
            status_code=422,
            details={"field": field_name},
        )
    return dec.quantize(DECIMAL_2, rounding=ROUND_HALF_UP)


def is_postgresql(db: Session) -> bool:
    """Return True when the active SQLAlchemy session is connected to PostgreSQL."""
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _next_sequence_doc_no(
    db: Session,
    *,
    seq_name: str,
    prefix: str,
    model_cls: type[Any],
    column_attr: Any,
) -> str:
    """Generate concurrency-safe PREFIX-YYYY-NNN via PostgreSQL sequence with SQLite fallback."""
    year = datetime.now(UTC).year
    if is_postgresql(db):
        seq_val = int(db.execute(text(f"SELECT nextval('{seq_name}')")).scalar_one())
        return f"{prefix}-{year}-{seq_val:03d}"

    max_id = int(db.execute(select(func.coalesce(func.max(model_cls.id), 0))).scalar_one())
    candidate_num = max_id + 1
    while True:
        candidate = f"{prefix}-{year}-{candidate_num:03d}"
        exists = db.execute(
            select(model_cls.id).where(column_attr == candidate)
        ).scalar_one_or_none()
        if exists is None:
            return candidate
        candidate_num += 1


def generate_case_no(db: Session) -> str:
    return _next_sequence_doc_no(
        db,
        seq_name="seq_case_no",
        prefix="CASE",
        model_cls=RfqCase,
        column_attr=RfqCase.case_no,
    )


def generate_srfq_no(db: Session) -> str:
    from app.models.procurement import SupplierRfq

    return _next_sequence_doc_no(
        db,
        seq_name="seq_srfq_no",
        prefix="SRFQ",
        model_cls=SupplierRfq,
        column_attr=SupplierRfq.srfq_no,
    )


def generate_quotation_no(db: Session) -> str:
    return _next_sequence_doc_no(
        db,
        seq_name="seq_quo_no",
        prefix="QUO",
        model_cls=Quotation,
        column_attr=Quotation.quotation_no,
    )


def generate_po_no(db: Session) -> str:
    return _next_sequence_doc_no(
        db,
        seq_name="seq_po_no",
        prefix="PO",
        model_cls=PurchaseOrder,
        column_attr=PurchaseOrder.po_no,
    )


def generate_invoice_no(db: Session) -> str:
    return _next_sequence_doc_no(
        db,
        seq_name="seq_inv_no",
        prefix="INV",
        model_cls=CommercialInvoice,
        column_attr=CommercialInvoice.invoice_no,
    )


def get_setting_decimal(db: Session, key: str, default: Decimal) -> Decimal:
    """Read a numeric setting from `system_settings` as a 2-decimal Decimal."""
    row = db.execute(select(SystemSetting).where(SystemSetting.key == key)).scalar_one_or_none()
    if row is None or row.value_json is None:
        return q2(default)
    try:
        return q2(Decimal(str(row.value_json)))
    except (InvalidOperation, ValueError):
        return q2(default)


def get_setting_int(db: Session, key: str, default: int) -> int:
    """Read an integer setting from `system_settings`."""
    row = db.execute(select(SystemSetting).where(SystemSetting.key == key)).scalar_one_or_none()
    if row is None or row.value_json is None or isinstance(row.value_json, bool):
        return default
    try:
        val = int(row.value_json)
        return val if val > 0 else default
    except (ValueError, TypeError):
        return default


@dataclass(frozen=True)
class InventoryClassification:
    """Deterministic line-item inventory vs. procurement decision (no partial shipment)."""

    available_qty: int
    avg_purchase_price: Decimal | None
    fulfillment_source: str
    confirmed_unit_cost: Decimal | None


def classify_line_inventory(
    *,
    requested_qty: int,
    available_qty: int,
    avg_purchase_price: Decimal | str | int | None,
    part_number: str,
) -> InventoryClassification:
    """Classify a single RFQ case item as INVENTORY or PROCUREMENT without partial shipment.

    - If `available_qty >= requested_qty`: requires positive `avg_purchase_price` -> INVENTORY.
      If `avg_purchase_price` is missing or <= 0, raises 422 UNREGISTERED_COST.
    - If `available_qty < requested_qty`: full requested quantity becomes PROCUREMENT
      (partial shipment is strictly forbidden).
    """
    parsed_avg: Decimal | None = None
    if avg_purchase_price is not None and str(avg_purchase_price).strip() != "":
        parsed_avg = q2(Decimal(str(avg_purchase_price).strip()))

    if available_qty >= requested_qty:
        if parsed_avg is None or parsed_avg <= Decimal("0.00"):
            raise ValidationError(
                f"Product '{part_number}' has sufficient inventory ({available_qty} >= "
                f"{requested_qty}) but no valid average purchase price is registered in ERP.",
                code="UNREGISTERED_COST",
                status_code=422,
                details={
                    "part_number": part_number,
                    "requested_qty": requested_qty,
                    "available_qty": available_qty,
                    "avg_purchase_price": format_money_optional(parsed_avg),
                },
            )
        return InventoryClassification(
            available_qty=available_qty,
            avg_purchase_price=parsed_avg,
            fulfillment_source="INVENTORY",
            confirmed_unit_cost=parsed_avg,
        )

    # Partial shipment forbidden: even when available_qty > 0, full quantity is PROCUREMENT.
    return InventoryClassification(
        available_qty=available_qty,
        avg_purchase_price=parsed_avg,
        fulfillment_source="PROCUREMENT",
        confirmed_unit_cost=None,
    )


@dataclass(frozen=True)
class LinePriceCalculation:
    """Deterministic pricing breakdown for one quotation line item."""

    case_item_id: int
    product_cache_id: int
    line_no: int
    part_number: str
    product_name: str
    hs_code: str
    origin_country: str
    fulfillment_source: str
    quantity: int
    unit: str
    unit_cost: Decimal
    markup_rate: Decimal
    unit_sell_price: Decimal
    line_cost: Decimal
    line_sell: Decimal
    origin_mismatch_flag: bool


@dataclass(frozen=True)
class CasePriceCalculation:
    """Deterministic pricing, margin, and lead time summary for an RFQ case."""

    case_id: int
    applied_markup_rate: Decimal
    total_cost: Decimal
    total_sell: Decimal
    surcharge_amount: Decimal
    grand_total: Decimal
    gross_profit: Decimal
    gross_margin_rate: Decimal
    min_gross_margin_rate: Decimal
    is_below_min_margin: bool
    required_approver_role: str
    delivery_lead_time_days: int
    delivery_lead_time_text: str
    items: list[LinePriceCalculation]


def calculate_line_price(
    *,
    unit_cost: Decimal,
    quantity: int,
    markup_rate: Decimal,
) -> tuple[Decimal, Decimal, Decimal]:
    """Compute (unit_sell_price, line_cost, line_sell) strictly with Decimal ROUND_HALF_UP."""
    cost = q2(unit_cost)
    rate = q2(markup_rate)
    if cost < Decimal("0.00"):
        raise ValidationError("Unit cost cannot be negative.", status_code=422)
    if rate < Decimal("0.00"):
        raise ValidationError("Markup rate cannot be negative.", status_code=422)
    if quantity <= 0:
        raise ValidationError("Quantity must be positive.", status_code=422)

    multiplier = Decimal("1") + (rate / HUNDRED)
    unit_sell_price = (cost * multiplier).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)
    line_cost = (cost * Decimal(quantity)).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)
    line_sell = (unit_sell_price * Decimal(quantity)).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)

    if unit_sell_price <= Decimal("0.00") or line_sell <= Decimal("0.00"):
        raise ValidationError(
            "Calculated unit sell price and line sell total must be strictly greater than 0.00.",
            code="INVALID_SELL_PRICE",
            status_code=422,
        )
    return unit_sell_price, line_cost, line_sell


def _compute_delivery_lead_time(
    db: Session,
    *,
    case_items: list[RfqCaseItem],
    quote_items_by_id: dict[int, SupplierQuoteItem],
    quotes_by_id: dict[int, SupplierQuote],
    products_by_id: dict[int, ProductCache],
) -> tuple[int, str]:
    """Derive deterministic customer delivery lead time in days and human-readable text."""
    buffer_days = get_setting_int(
        db,
        "inspection_shipping_buffer_days",
        DEFAULT_INSPECTION_SHIPPING_BUFFER_DAYS,
    )
    procurement_items = [ci for ci in case_items if ci.fulfillment_source == "PROCUREMENT"]
    if not procurement_items:
        return (
            buffer_days,
            f"{buffer_days} days after order (in-stock inspection/shipping {buffer_days}d)",
        )

    supplier_lead_days: list[int] = []
    for ci in procurement_items:
        item_lead: int | None = None
        if ci.selected_quote_item_id and ci.selected_quote_item_id in quote_items_by_id:
            sqi = quote_items_by_id[ci.selected_quote_item_id]
            item_lead = sqi.lead_time_days
            if item_lead is None and sqi.supplier_quote_id in quotes_by_id:
                item_lead = quotes_by_id[sqi.supplier_quote_id].lead_time_days
        if item_lead is None and ci.product_cache_id and ci.selected_supplier_id:
            prod = products_by_id.get(ci.product_cache_id)
            if prod and isinstance(prod.suppliers_json, list):
                for sup in prod.suppliers_json:
                    if (
                        isinstance(sup, dict)
                        and sup.get("erp_supplier_id") == ci.selected_supplier_id
                        and isinstance(sup.get("lead_time_days"), int)
                        and int(sup["lead_time_days"]) > 0
                    ):
                        item_lead = int(sup["lead_time_days"])
                        break
        if item_lead is not None and item_lead > 0:
            supplier_lead_days.append(item_lead)

    if supplier_lead_days:
        max_sup_days = max(supplier_lead_days)
        total_days = max_sup_days + buffer_days
        return (
            total_days,
            f"{total_days} days after order "
            f"(supplier {max_sup_days}d + inspection/shipping {buffer_days}d)",
        )

    return (
        buffer_days,
        f"{buffer_days} days after order (inspection/shipping {buffer_days}d)",
    )


def calculate_case_pricing(
    db: Session,
    case_id: int,
    *,
    markup_rate_override: Decimal | None = None,
    surcharge_amount_override: Decimal | None = None,
) -> CasePriceCalculation:
    """Calculate deterministic pricing, totals, gross margin, and approval role for a case.

    Reads confirmed unit costs, quantities, trade metadata, and policy settings exclusively
    from the database. `markup_rate_override` is only used by human-authenticated quotation
    create/update endpoints and never injected by AI agent tools.
    """
    case = db.execute(select(RfqCase).where(RfqCase.id == case_id)).scalar_one_or_none()
    if case is None:
        raise NotFoundError(f"RFQ case {case_id} was not found.", details={"case_id": case_id})

    case_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case.id)
            .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
        ).scalars()
    )
    if not case_items:
        raise ValidationError(
            f"RFQ case {case.case_no} has no line items.",
            code="NO_CASE_ITEMS",
            status_code=422,
            details={"case_id": case.id},
        )

    default_markup = get_setting_decimal(db, "default_markup_rate", DEFAULT_MARKUP_RATE)
    min_margin_rate = get_setting_decimal(
        db,
        "min_gross_margin_rate",
        DEFAULT_MIN_GROSS_MARGIN_RATE,
    )
    applied_markup = (
        q2(markup_rate_override) if markup_rate_override is not None else default_markup
    )
    if applied_markup < Decimal("0.00"):
        raise ValidationError(
            "Markup rate cannot be negative.",
            code="INVALID_MARKUP_RATE",
            status_code=422,
            details={"markup_rate": format_money(applied_markup)},
        )

    surcharge = (
        q2(surcharge_amount_override)
        if surcharge_amount_override is not None
        else q2(case.surcharge_amount)
    )
    if surcharge < Decimal("0.00"):
        raise ValidationError(
            "Surcharge amount cannot be negative.",
            code="INVALID_SURCHARGE_AMOUNT",
            status_code=422,
            details={"surcharge_amount": format_money(surcharge)},
        )

    product_ids = {ci.product_cache_id for ci in case_items if ci.product_cache_id is not None}
    products_by_id: dict[int, ProductCache] = {}
    trade_meta_by_product_id: dict[int, ProductTradeMeta] = {}
    if product_ids:
        for prod in db.execute(
            select(ProductCache).where(ProductCache.id.in_(product_ids))
        ).scalars():
            products_by_id[prod.id] = prod
        for meta in db.execute(
            select(ProductTradeMeta).where(ProductTradeMeta.product_cache_id.in_(product_ids))
        ).scalars():
            trade_meta_by_product_id[meta.product_cache_id] = meta

    quote_item_ids = {
        ci.selected_quote_item_id for ci in case_items if ci.selected_quote_item_id is not None
    }
    quote_items_by_id: dict[int, SupplierQuoteItem] = {}
    quotes_by_id: dict[int, SupplierQuote] = {}
    if quote_item_ids:
        for sqi in db.execute(
            select(SupplierQuoteItem).where(SupplierQuoteItem.id.in_(quote_item_ids))
        ).scalars():
            quote_items_by_id[sqi.id] = sqi
        quote_ids = {sqi.supplier_quote_id for sqi in quote_items_by_id.values()}
        if quote_ids:
            for sq in db.execute(
                select(SupplierQuote).where(SupplierQuote.id.in_(quote_ids))
            ).scalars():
                quotes_by_id[sq.id] = sq

    calculated_lines: list[LinePriceCalculation] = []
    total_cost = Decimal("0.00")
    total_sell = Decimal("0.00")

    for ci in case_items:
        if ci.product_cache_id is None or ci.product_cache_id not in products_by_id:
            raise ValidationError(
                f"Line {ci.line_no} ('{ci.raw_product_name}') is not matched to a catalog product.",
                code="UNMATCHED_PRODUCT",
                status_code=422,
                details={"case_item_id": ci.id, "line_no": ci.line_no},
            )
        product = products_by_id[ci.product_cache_id]
        trade_meta = trade_meta_by_product_id.get(product.id)
        if (
            trade_meta is None
            or not (trade_meta.hs_code or "").strip()
            or not (trade_meta.origin_country or "").strip()
        ):
            raise ValidationError(
                f"Product '{product.part_number}' is missing required trade metadata "
                "(hs_code and origin_country).",
                code="MISSING_TRADE_META",
                status_code=422,
                details={"part_number": product.part_number, "product_cache_id": product.id},
            )
        if ci.fulfillment_source not in ("INVENTORY", "PROCUREMENT"):
            raise ConflictError(
                f"Line {ci.line_no} ('{product.part_number}') has not completed inventory "
                "classification yet.",
                code="SOURCING_NOT_CONFIRMED",
                details={
                    "case_item_id": ci.id,
                    "part_number": product.part_number,
                    "fulfillment_source": ci.fulfillment_source,
                },
            )
        if ci.confirmed_unit_cost is None or q2(ci.confirmed_unit_cost) <= Decimal("0.00"):
            raise ConflictError(
                f"Line {ci.line_no} ('{product.part_number}') does not have a confirmed unit cost.",
                code="UNIT_COST_NOT_CONFIRMED",
                details={
                    "case_item_id": ci.id,
                    "part_number": product.part_number,
                    "fulfillment_source": ci.fulfillment_source,
                },
            )

        unit_cost = q2(ci.confirmed_unit_cost)
        unit_sell_price, line_cost, line_sell = calculate_line_price(
            unit_cost=unit_cost,
            quantity=ci.quantity,
            markup_rate=applied_markup,
        )

        origin_mismatch = False
        if ci.selected_quote_item_id and ci.selected_quote_item_id in quote_items_by_id:
            selected_sqi = quote_items_by_id[ci.selected_quote_item_id]
            origin_mismatch = bool(selected_sqi.origin_mismatch_flag)

        total_cost = (total_cost + line_cost).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)
        total_sell = (total_sell + line_sell).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)

        calculated_lines.append(
            LinePriceCalculation(
                case_item_id=ci.id,
                product_cache_id=product.id,
                line_no=ci.line_no,
                part_number=product.part_number,
                product_name=product.product_name,
                hs_code=trade_meta.hs_code.strip(),
                origin_country=trade_meta.origin_country.strip(),
                fulfillment_source=ci.fulfillment_source,
                quantity=ci.quantity,
                unit=ci.unit or product.unit or "EA",
                unit_cost=unit_cost,
                markup_rate=applied_markup,
                unit_sell_price=unit_sell_price,
                line_cost=line_cost,
                line_sell=line_sell,
                origin_mismatch_flag=origin_mismatch,
            )
        )

    if total_sell <= Decimal("0.00"):
        raise ValidationError(
            "Calculated quotation total sell price must be greater than 0.00.",
            code="INVALID_SELL_PRICE",
            status_code=422,
        )

    gross_profit = (total_sell - total_cost).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)
    gross_margin_rate = (
        ((total_sell - total_cost) / total_sell) * HUNDRED
    ).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)
    grand_total = (total_sell + surcharge).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)
    is_below_min_margin = gross_margin_rate < min_margin_rate
    required_approver_role = "MANAGER" if is_below_min_margin else "STAFF"

    lead_time_days, lead_time_text = _compute_delivery_lead_time(
        db,
        case_items=case_items,
        quote_items_by_id=quote_items_by_id,
        quotes_by_id=quotes_by_id,
        products_by_id=products_by_id,
    )

    return CasePriceCalculation(
        case_id=case.id,
        applied_markup_rate=applied_markup,
        total_cost=total_cost,
        total_sell=total_sell,
        surcharge_amount=surcharge,
        grand_total=grand_total,
        gross_profit=gross_profit,
        gross_margin_rate=gross_margin_rate,
        min_gross_margin_rate=min_margin_rate,
        is_below_min_margin=is_below_min_margin,
        required_approver_role=required_approver_role,
        delivery_lead_time_days=lead_time_days,
        delivery_lead_time_text=lead_time_text,
        items=calculated_lines,
    )
