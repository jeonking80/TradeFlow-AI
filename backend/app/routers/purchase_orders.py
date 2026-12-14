"""Purchase order creation (PROCUREMENT items only), listing, detail, and PDF router."""

from __future__ import annotations

import math
import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import (
    ConflictError,
    InvalidStateTransitionError,
    NotFoundError,
    ValidationError,
)
from app.core.security import get_current_user
from app.db import get_db
from app.models.cases import RfqCase, RfqCaseItem
from app.models.enums import CaseStatus, PurchaseOrderStatus, QuotationStatus
from app.models.master import ProductCache, User
from app.models.operations import ErpSyncLog
from app.models.procurement import SupplierQuote
from app.models.trade_docs import PurchaseOrder, PurchaseOrderItem, Quotation
from app.schemas.purchase_orders import (
    PurchaseOrderCreateRequest,
    PurchaseOrderCreateResponse,
    PurchaseOrderItemResponse,
    PurchaseOrderListResponse,
    PurchaseOrderResponse,
    PurchaseOrderSyncResponse,
)
from app.services.erp_client import (
    ErpClient,
    get_erp_client,
    sync_purchase_order_to_erp,
)
from app.services.pdf_service import generate_purchase_order_pdf, pdf_content_disposition
from app.services.pricing_service import DECIMAL_2, format_money, generate_po_no, q2

router = APIRouter(prefix="/purchase-orders", tags=["purchase-orders"])


def serialize_purchase_order(
    po: PurchaseOrder,
    items: list[PurchaseOrderItem],
    *,
    erp_error_message: str | None = None,
    purchase_price_recorded_to_erp: bool = False,
) -> PurchaseOrderResponse:
    """Convert a PurchaseOrder ORM entity and its items into the canonical DTO."""
    ordered_items = sorted(items, key=lambda row: (row.line_no, row.id))
    return PurchaseOrderResponse(
        id=po.id,
        po_id=po.id,
        po_no=po.po_no,
        case_id=po.case_id,
        erp_supplier_id=po.erp_supplier_id,
        erp_supplier_code=po.erp_supplier_code,
        supplier_name=po.supplier_name,
        currency=po.currency.strip(),
        total_amount=format_money(po.total_amount),
        idempotency_key=str(po.idempotency_key),
        status=po.status,
        erp_po_no=po.erp_po_no,
        erp_synced_at=po.erp_synced_at,
        erp_error_message=erp_error_message,
        purchase_price_recorded_to_erp=purchase_price_recorded_to_erp,
        expected_delivery_date=po.expected_delivery_date,
        notes=po.notes,
        items=[
            PurchaseOrderItemResponse(
                id=item.id,
                case_item_id=item.case_item_id,
                line_no=item.line_no,
                part_number=item.part_number,
                product_name=item.product_name,
                quantity=item.quantity,
                unit=item.unit,
                unit_cost=format_money(item.unit_cost),
                line_total=format_money(item.line_total),
            )
            for item in ordered_items
        ],
        created_at=po.created_at,
    )


def load_po_sync_metadata(
    db: Session,
    pos: list[PurchaseOrder],
) -> tuple[dict[int, str | None], dict[int, bool]]:
    """Load latest PO_REGISTER error_message and PRICE_HISTORY_UPDATE success flags."""
    if not pos:
        return {}, {}
    po_ids = [po.id for po in pos]
    status_by_id = {po.id: po.status for po in pos}
    logs = list(
        db.execute(
            select(ErpSyncLog)
            .where(
                ErpSyncLog.entity_type == "PURCHASE_ORDER",
                ErpSyncLog.entity_id.in_(po_ids),
                ErpSyncLog.sync_type.in_(("PO_REGISTER", "PRICE_HISTORY_UPDATE")),
            )
            .order_by(ErpSyncLog.created_at.desc(), ErpSyncLog.id.desc())
        ).scalars()
    )
    error_by_po: dict[int, str | None] = {pid: None for pid in po_ids}
    price_recorded_by_po: dict[int, bool] = {pid: False for pid in po_ids}
    for log in logs:
        if log.entity_id is None:
            continue
        pid = int(log.entity_id)
        if (
            log.sync_type == "PO_REGISTER"
            and log.status == "FAILED"
            and status_by_id.get(pid) == PurchaseOrderStatus.ERP_SYNC_FAILED.value
            and error_by_po.get(pid) is None
        ):
            error_by_po[pid] = log.error_message
        elif log.sync_type == "PRICE_HISTORY_UPDATE" and log.status == "SUCCESS":
            price_recorded_by_po[pid] = True
    return error_by_po, price_recorded_by_po


def _load_po_items_map(
    db: Session,
    po_ids: list[int],
) -> dict[int, list[PurchaseOrderItem]]:
    if not po_ids:
        return {}
    rows = list(
        db.execute(
            select(PurchaseOrderItem)
            .where(PurchaseOrderItem.purchase_order_id.in_(po_ids))
            .order_by(PurchaseOrderItem.purchase_order_id.asc(), PurchaseOrderItem.line_no.asc())
        ).scalars()
    )
    grouped: dict[int, list[PurchaseOrderItem]] = {pid: [] for pid in po_ids}
    for row in rows:
        grouped.setdefault(row.purchase_order_id, []).append(row)
    return grouped


def _resolve_supplier_metadata(
    db: Session,
    *,
    case_id: int,
    erp_supplier_id: int,
    products_by_id: dict[int, ProductCache],
) -> tuple[str | None, str, str | None]:
    """Resolve (erp_supplier_code, supplier_name, delivery_terms) for a supplier ID."""
    quote = db.execute(
        select(SupplierQuote)
        .where(
            SupplierQuote.case_id == case_id,
            SupplierQuote.erp_supplier_id == erp_supplier_id,
        )
        .order_by(SupplierQuote.is_selected.desc(), SupplierQuote.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if quote is not None:
        delivery_terms = (
            quote.lead_time_text
            or (f"{quote.lead_time_days} days" if quote.lead_time_days else None)
        )
        return quote.erp_supplier_code, quote.supplier_name, delivery_terms

    for prod in products_by_id.values():
        for entry in list(prod.suppliers_json or []):
            if not isinstance(entry, dict):
                continue
            raw_id = entry.get("erp_supplier_id")
            if raw_id == erp_supplier_id:
                code = str(entry.get("erp_supplier_code") or "").strip() or None
                name = str(entry.get("supplier_name") or f"Supplier #{erp_supplier_id}").strip()
                lt = entry.get("lead_time_days")
                delivery = f"{lt} days" if isinstance(lt, int) and lt > 0 else None
                return code, name, delivery

    return None, f"Supplier #{erp_supplier_id}", None


@router.get("", response_model=PurchaseOrderListResponse)
def list_purchase_orders(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    case_id: int | None = Query(default=None, ge=1),
    status_filter: str | None = Query(default=None, alias="status"),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PurchaseOrderListResponse:
    """List purchase orders with pagination and filters."""
    stmt = select(PurchaseOrder)
    if case_id is not None:
        stmt = stmt.where(PurchaseOrder.case_id == case_id)
    if status_filter is not None:
        stmt = stmt.where(PurchaseOrder.status == status_filter)

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    rows = list(
        db.execute(
            stmt.order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )
    items_map = _load_po_items_map(db, [po.id for po in rows])
    error_by_po, price_recorded_by_po = load_po_sync_metadata(db, rows)
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    return PurchaseOrderListResponse(
        items=[
            serialize_purchase_order(
                po,
                items_map.get(po.id, []),
                erp_error_message=error_by_po.get(po.id),
                purchase_price_recorded_to_erp=price_recorded_by_po.get(po.id, False),
            )
            for po in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=PurchaseOrderCreateResponse, status_code=status.HTTP_201_CREATED)
def create_purchase_orders(
    payload: PurchaseOrderCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> PurchaseOrderCreateResponse:
    """Create 1 PO per selected supplier covering ONLY PROCUREMENT items of an ORDERED case."""
    case = db.execute(select(RfqCase).where(RfqCase.id == payload.case_id)).scalar_one_or_none()
    if case is None:
        raise NotFoundError(
            f"RFQ case {payload.case_id} was not found.",
            details={"case_id": payload.case_id},
        )

    if case.status != CaseStatus.ORDERED:
        raise InvalidStateTransitionError(
            f"Purchase orders can only be created when case {case.case_no} is in 'ORDERED' "
            f"status (current: '{case.status.value}').",
            details={
                "case_id": case.id,
                "current_status": case.status.value,
                "allowed_from_statuses": [CaseStatus.ORDERED.value],
            },
        )

    approved_quotation = db.execute(
        select(Quotation)
        .where(
            Quotation.case_id == case.id,
            Quotation.status == QuotationStatus.APPROVED.value,
        )
        .order_by(Quotation.version.desc(), Quotation.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if approved_quotation is None:
        raise ConflictError(
            f"Case {case.case_no} does not have an APPROVED quotation.",
            code="NO_APPROVED_QUOTATION",
            details={"case_id": case.id},
        )

    case_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case.id)
            .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
        ).scalars()
    )
    procurement_items = [ci for ci in case_items if ci.fulfillment_source == "PROCUREMENT"]
    excluded_inventory_count = sum(1 for ci in case_items if ci.fulfillment_source == "INVENTORY")

    if not procurement_items:
        raise ConflictError(
            f"Case {case.case_no} has no PROCUREMENT items; all items are fulfilled from "
            "INVENTORY and do not require a purchase order.",
            code="NO_PROCUREMENT_ITEMS",
            details={
                "case_id": case.id,
                "excluded_inventory_item_count": excluded_inventory_count,
            },
        )

    product_ids = {
        ci.product_cache_id for ci in procurement_items if ci.product_cache_id is not None
    }
    products_by_id: dict[int, ProductCache] = {}
    if product_ids:
        for prod in db.execute(
            select(ProductCache).where(ProductCache.id.in_(product_ids))
        ).scalars():
            products_by_id[prod.id] = prod

    grouped_by_supplier: dict[int, list[RfqCaseItem]] = {}
    for ci in procurement_items:
        sup_id = ci.selected_supplier_id or case.selected_supplier_id
        if sup_id is None:
            raise ValidationError(
                f"Procurement item line {ci.line_no} does not have a selected supplier.",
                code="MISSING_SUPPLIER_SELECTION",
                status_code=422,
                details={"case_item_id": ci.id, "line_no": ci.line_no},
            )
        if ci.product_cache_id is None or ci.product_cache_id not in products_by_id:
            raise ValidationError(
                f"Procurement item line {ci.line_no} is not matched to a catalog product.",
                code="UNMATCHED_PRODUCT",
                status_code=422,
                details={"case_item_id": ci.id, "line_no": ci.line_no},
            )
        if ci.confirmed_unit_cost is None or q2(ci.confirmed_unit_cost) <= Decimal("0.00"):
            raise ValidationError(
                f"Procurement item line {ci.line_no} does not have a confirmed unit cost.",
                code="UNIT_COST_NOT_CONFIRMED",
                status_code=422,
                details={"case_item_id": ci.id, "line_no": ci.line_no},
            )
        grouped_by_supplier.setdefault(sup_id, []).append(ci)

    # Check active PO uniqueness per (case_id, erp_supplier_id)
    existing_active_pos = list(
        db.execute(
            select(PurchaseOrder).where(
                PurchaseOrder.case_id == case.id,
                PurchaseOrder.erp_supplier_id.in_(list(grouped_by_supplier.keys())),
                PurchaseOrder.status != PurchaseOrderStatus.CANCELLED.value,
            )
        ).scalars()
    )
    if existing_active_pos:
        conflict_po = existing_active_pos[0]
        raise ConflictError(
            f"An active purchase order ({conflict_po.po_no}) already exists for case "
            f"{case.case_no} and supplier {conflict_po.erp_supplier_id}.",
            code="DUPLICATE_PO",
            details={
                "case_id": case.id,
                "existing_po_id": conflict_po.id,
                "existing_po_no": conflict_po.po_no,
                "erp_supplier_id": conflict_po.erp_supplier_id,
            },
        )

    created_pairs: list[tuple[PurchaseOrder, list[PurchaseOrderItem]]] = []
    for sup_id in sorted(grouped_by_supplier.keys()):
        sup_items = grouped_by_supplier[sup_id]
        sup_code, sup_name, delivery_terms = _resolve_supplier_metadata(
            db,
            case_id=case.id,
            erp_supplier_id=sup_id,
            products_by_id=products_by_id,
        )

        po_total = Decimal("0.00")
        prepared_lines: list[dict[str, Any]] = []
        for idx, ci in enumerate(sup_items, start=1):
            prod = products_by_id[ci.product_cache_id]  # type: ignore[index]
            unit_cost = q2(ci.confirmed_unit_cost)  # type: ignore[arg-type]
            line_total = (unit_cost * Decimal(ci.quantity)).quantize(
                DECIMAL_2, rounding=ROUND_HALF_UP
            )
            po_total = (po_total + line_total).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)
            prepared_lines.append(
                {
                    "case_item_id": ci.id,
                    "product_cache_id": prod.id,
                    "erp_product_id": prod.erp_product_id,
                    "line_no": idx,
                    "part_number": prod.part_number,
                    "product_name": prod.product_name,
                    "quantity": ci.quantity,
                    "unit": ci.unit or prod.unit or "EA",
                    "unit_cost": unit_cost,
                    "line_total": line_total,
                }
            )

        po = PurchaseOrder(
            po_no=generate_po_no(db),
            case_id=case.id,
            quotation_id=approved_quotation.id,
            erp_supplier_id=sup_id,
            erp_supplier_code=sup_code,
            supplier_name=sup_name,
            currency="USD",
            total_amount=po_total,
            delivery_terms=delivery_terms or case.incoterms,
            expected_delivery_date=payload.expected_delivery_date,
            payment_terms="T/T 30 days",
            notes=payload.notes,
            status=PurchaseOrderStatus.CREATED.value,
            idempotency_key=uuid.uuid4(),
            created_by=current_user.id,
        )
        db.add(po)
        db.flush()

        po_item_rows: list[PurchaseOrderItem] = []
        for line in prepared_lines:
            poi = PurchaseOrderItem(purchase_order_id=po.id, **line)
            db.add(poi)
            po_item_rows.append(poi)
        db.flush()

        _, pdf_path = generate_purchase_order_pdf(
            po=po,
            items=po_item_rows,
            case=case,
            persist=True,
        )
        po.pdf_storage_path = pdf_path
        db.add(po)
        created_pairs.append((po, po_item_rows))

    db.commit()

    serialized_pos: list[PurchaseOrderResponse] = []
    for po, po_item_rows in created_pairs:
        db.refresh(po)
        for poi in po_item_rows:
            db.refresh(poi)
        po, _ = sync_purchase_order_to_erp(
            db,
            po=po,
            items=po_item_rows,
            triggered_by=current_user.id,
            erp_client=erp_client,
            previous_retry_count=0,
        )
        meta: dict[str, Any] = getattr(po, "_last_sync_meta", {})
        serialized_pos.append(
            serialize_purchase_order(
                po,
                po_item_rows,
                erp_error_message=meta.get("error_message"),
                purchase_price_recorded_to_erp=bool(
                    meta.get("purchase_price_recorded_to_erp", False)
                ),
            )
        )

    first = serialized_pos[0]
    return PurchaseOrderCreateResponse(
        **first.model_dump(),
        purchase_orders=serialized_pos,
        excluded_inventory_item_count=excluded_inventory_count,
    )


@router.get("/{po_id}", response_model=PurchaseOrderResponse)
def get_purchase_order(
    po_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PurchaseOrderResponse:
    """Fetch purchase order details and items."""
    po = db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id)).scalar_one_or_none()
    if po is None:
        raise NotFoundError(
            f"Purchase order {po_id} was not found.",
            details={"po_id": po_id},
        )
    items = list(
        db.execute(
            select(PurchaseOrderItem)
            .where(PurchaseOrderItem.purchase_order_id == po.id)
            .order_by(PurchaseOrderItem.line_no.asc())
        ).scalars()
    )
    error_by_po, price_recorded_by_po = load_po_sync_metadata(db, [po])
    return serialize_purchase_order(
        po,
        items,
        erp_error_message=error_by_po.get(po.id),
        purchase_price_recorded_to_erp=price_recorded_by_po.get(po.id, False),
    )


@router.post("/{po_id}/sync-erp", response_model=PurchaseOrderSyncResponse)
def sync_purchase_order_erp(
    po_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> PurchaseOrderSyncResponse:
    """Manually retry or replay ERP PO registration reusing the exact same UUID idempotency_key."""
    po = db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id)).scalar_one_or_none()
    if po is None:
        raise NotFoundError(
            f"Purchase order {po_id} was not found.",
            details={"po_id": po_id},
        )

    if po.status == PurchaseOrderStatus.CANCELLED.value:
        raise ConflictError(
            f"Purchase order {po.po_no} is CANCELLED and cannot be synced to ERP.",
            code="PO_CANCELLED",
            details={"po_id": po.id, "status": po.status},
        )

    items = list(
        db.execute(
            select(PurchaseOrderItem)
            .where(PurchaseOrderItem.purchase_order_id == po.id)
            .order_by(PurchaseOrderItem.line_no.asc())
        ).scalars()
    )

    max_prior_retry = db.execute(
        select(func.max(ErpSyncLog.retry_count)).where(
            ErpSyncLog.sync_type == "PO_REGISTER",
            ErpSyncLog.entity_type == "PURCHASE_ORDER",
            ErpSyncLog.entity_id == po.id,
        )
    ).scalar_one_or_none()
    next_retry_count = int(max_prior_retry) + 1 if max_prior_retry is not None else 0

    po, _ = sync_purchase_order_to_erp(
        db,
        po=po,
        items=items,
        triggered_by=current_user.id,
        erp_client=erp_client,
        previous_retry_count=next_retry_count,
    )
    meta: dict[str, Any] = getattr(po, "_last_sync_meta", {})
    serialized = serialize_purchase_order(
        po,
        items,
        erp_error_message=meta.get("error_message"),
        purchase_price_recorded_to_erp=bool(meta.get("purchase_price_recorded_to_erp", False)),
    )
    return PurchaseOrderSyncResponse(
        **serialized.model_dump(),
        idempotent_replay=bool(meta.get("idempotent_replay", False)),
        retry_count=next_retry_count,
        sync_log_id=meta.get("sync_log_id"),
    )


@router.get("/{po_id}/pdf")
def download_purchase_order_pdf(
    po_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Generate and stream the English Purchase Order PDF."""
    po = db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id)).scalar_one_or_none()
    if po is None:
        raise NotFoundError(
            f"Purchase order {po_id} was not found.",
            details={"po_id": po_id},
        )
    case = db.execute(select(RfqCase).where(RfqCase.id == po.case_id)).scalar_one()
    items = list(
        db.execute(
            select(PurchaseOrderItem)
            .where(PurchaseOrderItem.purchase_order_id == po.id)
            .order_by(PurchaseOrderItem.line_no.asc())
        ).scalars()
    )
    pdf_bytes, saved_path = generate_purchase_order_pdf(
        po=po,
        items=items,
        case=case,
        persist=True,
    )
    if saved_path and po.pdf_storage_path != saved_path:
        po.pdf_storage_path = saved_path
        db.add(po)
        db.commit()

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": pdf_content_disposition(po.po_no)},
    )
