"""Deterministic supplier quote comparison, origin verification, and selection service."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import (
    AppError,
    ConflictError,
    InvalidStateTransitionError,
    NotFoundError,
    ValidationError,
)
from app.core.state_machine import TERMINAL_STATES
from app.models.cases import RfqCase, RfqCaseItem
from app.models.enums import CaseStatus
from app.models.master import ProductCache, ProductTradeMeta, User
from app.models.operations import ErpSyncLog
from app.models.procurement import SupplierQuote, SupplierQuoteItem, SupplierRfq
from app.services.erp_client import ErpClient, ErpUpstreamError
from app.services.extraction_service import normalize_country
from app.services.pricing_service import DECIMAL_2, format_money, q2

COMPARISON_RULE = "TOTAL_COST_ASC_THEN_LEAD_TIME_ASC"


def _load_case_context(
    db: Session,
    case_id: int,
) -> tuple[
    RfqCase,
    list[RfqCaseItem],
    dict[int, ProductCache],
    dict[int, ProductTradeMeta],
]:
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

    return case, case_items, products_by_id, trade_meta_by_product_id


def _resolve_part_number(
    ci: RfqCaseItem | None,
    products_by_id: dict[int, ProductCache],
    fallback_product_id: int | None = None,
) -> str:
    pid = ci.product_cache_id if ci is not None else fallback_product_id
    if pid is not None and pid in products_by_id:
        return products_by_id[pid].part_number
    if ci is not None and ci.raw_part_number:
        return ci.raw_part_number
    if ci is not None:
        return ci.raw_product_name
    return "UNKNOWN"


def compare_supplier_quotes(db: Session, case_id: int) -> dict[str, Any]:
    """Deterministically rank all supplier quotes for a case and flag origin mismatches.

    Ranking sort key (ascending):
    1. Complete coverage of all PROCUREMENT items (`is_complete_quote = True` first)
    2. Lowest total procurement cost (`Decimal`)
    3. Shortest lead time (`lead_time_days`, None -> 9999)
    4. Earliest `received_at`
    5. Lowest `erp_supplier_id`
    """
    case, case_items, products_by_id, trade_meta_by_product_id = _load_case_context(db, case_id)
    if case.status in TERMINAL_STATES:
        raise InvalidStateTransitionError(
            f"Cannot compare supplier quotes for case {case.case_no} in terminal status "
            f"'{case.status.value}'.",
            details={"case_id": case.id, "current_status": case.status.value},
        )
    case_items_by_id = {ci.id: ci for ci in case_items}

    quotes = list(
        db.execute(
            select(SupplierQuote)
            .where(SupplierQuote.case_id == case.id)
            .order_by(SupplierQuote.received_at.asc(), SupplierQuote.id.asc())
        ).scalars()
    )
    if not quotes:
        raise ValidationError(
            f"No supplier quotes have been recorded for case {case.case_no}.",
            code="NO_SUPPLIER_QUOTES",
            status_code=422,
            details={"case_id": case.id},
        )

    procurement_ids = {ci.id for ci in case_items if ci.fulfillment_source == "PROCUREMENT"}
    required_item_ids = procurement_ids or {ci.id for ci in case_items}

    quote_items_by_quote: dict[int, list[SupplierQuoteItem]] = {q.id: [] for q in quotes}
    all_quote_items = list(
        db.execute(
            select(SupplierQuoteItem)
            .where(SupplierQuoteItem.supplier_quote_id.in_([q.id for q in quotes]))
            .order_by(SupplierQuoteItem.id.asc())
        ).scalars()
    )
    extra_prod_ids = {
        sqi.product_cache_id
        for sqi in all_quote_items
        if sqi.product_cache_id is not None and sqi.product_cache_id not in products_by_id
    }
    if extra_prod_ids:
        for prod in db.execute(
            select(ProductCache).where(ProductCache.id.in_(extra_prod_ids))
        ).scalars():
            products_by_id[prod.id] = prod
        for meta in db.execute(
            select(ProductTradeMeta).where(ProductTradeMeta.product_cache_id.in_(extra_prod_ids))
        ).scalars():
            trade_meta_by_product_id[meta.product_cache_id] = meta

    for sqi in all_quote_items:
        quote_items_by_quote[sqi.supplier_quote_id].append(sqi)

    evaluated: list[tuple[SupplierQuote, list[dict[str, Any]], list[dict[str, Any]]]] = []
    for sq in quotes:
        sq_items = quote_items_by_quote.get(sq.id, [])
        sq_items.sort(
            key=lambda i: (
                case_items_by_id[i.case_item_id].line_no
                if i.case_item_id in case_items_by_id
                else 9999,
                i.id,
            )
        )
        covered_ids: set[int] = set()
        total_cost = Decimal("0.00")
        has_origin_mismatch = False
        origin_mismatches: list[dict[str, Any]] = []
        serialized_items: list[dict[str, Any]] = []

        for sqi in sq_items:
            ci = case_items_by_id.get(sqi.case_item_id)
            effective_qty = ci.quantity if ci is not None else sqi.quantity
            unit_price = q2(sqi.unit_price)
            line_total = (unit_price * Decimal(effective_qty)).quantize(
                DECIMAL_2, rounding=ROUND_HALF_UP
            )
            sqi.unit_price = unit_price
            sqi.line_total = line_total
            total_cost = (total_cost + line_total).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)

            if unit_price > Decimal("0.00"):
                covered_ids.add(sqi.case_item_id)

            product_cache_id = sqi.product_cache_id or (ci.product_cache_id if ci else None)
            part_number = _resolve_part_number(ci, products_by_id, product_cache_id)

            mismatch = False
            master_origin: str | None = None
            if product_cache_id is not None and product_cache_id in trade_meta_by_product_id:
                master_origin = trade_meta_by_product_id[product_cache_id].origin_country
                if sqi.quoted_origin and master_origin:
                    quoted_norm = normalize_country(sqi.quoted_origin)
                    master_norm = normalize_country(master_origin)
                    mismatch = bool(quoted_norm and master_norm and quoted_norm != master_norm)

            sqi.origin_mismatch_flag = mismatch
            db.add(sqi)

            if mismatch:
                has_origin_mismatch = True
                origin_mismatches.append(
                    {
                        "part_number": part_number,
                        "master_origin": master_origin or "",
                        "quoted_origin": sqi.quoted_origin or "",
                    }
                )

            serialized_items.append(
                {
                    "supplier_quote_item_id": sqi.id,
                    "case_item_id": sqi.case_item_id,
                    "part_number": part_number,
                    "quantity": effective_qty,
                    "unit_price": format_money(unit_price),
                    "line_total": format_money(line_total),
                    "quoted_origin": sqi.quoted_origin,
                    "origin_mismatch_flag": mismatch,
                }
            )

        is_complete = bool(required_item_ids) and required_item_ids.issubset(covered_ids)
        sq.total_amount = total_cost
        sq.is_complete_quote = is_complete
        sq.has_origin_mismatch = has_origin_mismatch
        evaluated.append((sq, origin_mismatches, serialized_items))

    evaluated.sort(
        key=lambda entry: (
            0 if entry[0].is_complete_quote else 1,
            q2(entry[0].total_amount),
            entry[0].lead_time_days if entry[0].lead_time_days is not None else 9999,
            entry[0].received_at,
            entry[0].erp_supplier_id,
        )
    )

    recommended_quote: SupplierQuote | None = None
    ranked_quotes_dto: list[dict[str, Any]] = []
    for idx, (sq, origin_mismatches, serialized_items) in enumerate(evaluated, start=1):
        is_recommended = idx == 1
        sq.comparison_rank = idx
        sq.is_recommended = is_recommended
        db.add(sq)
        if is_recommended:
            recommended_quote = sq

        ranked_quotes_dto.append(
            {
                "supplier_quote_id": sq.id,
                "erp_supplier_id": sq.erp_supplier_id,
                "erp_supplier_code": sq.erp_supplier_code,
                "supplier_name": sq.supplier_name,
                "is_complete": bool(sq.is_complete_quote),
                "is_selected": bool(sq.is_selected),
                "total_cost": format_money(sq.total_amount),
                "lead_time_days": sq.lead_time_days,
                "rank": idx,
                "is_recommended": is_recommended,
                "origin_mismatches": origin_mismatches,
                "items": serialized_items,
            }
        )

    db.commit()

    return {
        "case_id": case.id,
        "comparison_rule": COMPARISON_RULE,
        "recommended_supplier_quote_id": recommended_quote.id if recommended_quote else None,
        "recommended_erp_supplier_code": (
            recommended_quote.erp_supplier_code if recommended_quote else None
        ),
        "recommended_supplier_name": (
            recommended_quote.supplier_name if recommended_quote else None
        ),
        "quotes": ranked_quotes_dto,
    }


def select_supplier_quote(
    db: Session,
    *,
    case_id: int,
    selection_mode: str,
    supplier_quote_id: int | None,
    item_selections: list[dict[str, int]] | None,
    selection_reason: str | None,
    current_user: User,
    erp_client: ErpClient | None = None,
) -> dict[str, Any]:
    """Confirm human supplier selection in SINGLE or SPLIT mode and lock confirmed unit costs."""
    del selection_reason  # Accepted by API contract for audit/UI notes
    case, case_items, products_by_id, _ = _load_case_context(db, case_id)

    if case.status != CaseStatus.WAITING_SUPPLIER_QUOTES:
        raise InvalidStateTransitionError(
            f"Supplier selection is only allowed while case {case.case_no} is in "
            f"'WAITING_SUPPLIER_QUOTES' status (current: '{case.status.value}').",
            details={
                "case_id": case.id,
                "current_status": case.status.value,
                "allowed_from_statuses": [CaseStatus.WAITING_SUPPLIER_QUOTES.value],
            },
        )

    case_items_by_id = {ci.id: ci for ci in case_items}
    procurement_items = [ci for ci in case_items if ci.fulfillment_source == "PROCUREMENT"]
    if not procurement_items:
        raise ConflictError(
            f"Case {case.case_no} has no PROCUREMENT items eligible for supplier selection.",
            code="NO_PROCUREMENT_ITEMS",
            details={"case_id": case.id},
        )
    required_case_items = procurement_items
    required_ids = {ci.id for ci in required_case_items}

    all_quotes = list(
        db.execute(select(SupplierQuote).where(SupplierQuote.case_id == case.id)).scalars()
    )
    quotes_by_id = {q.id: q for q in all_quotes}
    now_utc = datetime.now(UTC)

    selected_quote_ids: set[int] = set()
    selected_supplier_codes: set[str] = set()
    selected_total_cost = Decimal("0.00")

    if selection_mode == "SINGLE":
        if supplier_quote_id is None:
            raise ValidationError(
                "supplier_quote_id is required when selection_mode is 'SINGLE'.",
                code="VALIDATION_ERROR",
                status_code=422,
                details={"field": "supplier_quote_id"},
            )
        quote = quotes_by_id.get(supplier_quote_id)
        if quote is None:
            raise NotFoundError(
                f"Supplier quote {supplier_quote_id} was not found for case {case.case_no}.",
                details={"case_id": case.id, "supplier_quote_id": supplier_quote_id},
            )

        quote_items = list(
            db.execute(
                select(SupplierQuoteItem).where(SupplierQuoteItem.supplier_quote_id == quote.id)
            ).scalars()
        )
        quote_items_by_case_item = {sqi.case_item_id: sqi for sqi in quote_items}

        missing_ids = [
            cid
            for cid in required_ids
            if cid not in quote_items_by_case_item
            or q2(quote_items_by_case_item[cid].unit_price) <= Decimal("0.00")
        ]
        if missing_ids:
            raise ValidationError(
                "Selected supplier quote does not provide valid unit prices for all required "
                "procurement items.",
                code="INCOMPLETE_SUPPLIER_QUOTE",
                status_code=422,
                details={
                    "supplier_quote_id": quote.id,
                    "missing_case_item_ids": sorted(missing_ids),
                },
            )

        for ci in required_case_items:
            sqi = quote_items_by_case_item[ci.id]
            unit_cost = q2(sqi.unit_price)
            line_cost = (unit_cost * Decimal(ci.quantity)).quantize(
                DECIMAL_2, rounding=ROUND_HALF_UP
            )
            ci.confirmed_unit_cost = unit_cost
            ci.selected_supplier_id = quote.erp_supplier_id
            ci.selected_quote_item_id = sqi.id
            db.add(ci)
            selected_total_cost = (selected_total_cost + line_cost).quantize(
                DECIMAL_2, rounding=ROUND_HALF_UP
            )

        selected_quote_ids.add(quote.id)
        if quote.erp_supplier_code:
            selected_supplier_codes.add(quote.erp_supplier_code)
        case.selection_mode = "SINGLE"
        case.selected_supplier_id = quote.erp_supplier_id

    elif selection_mode == "SPLIT":
        if not item_selections:
            raise ValidationError(
                "item_selections is required and must be non-empty when selection_mode is 'SPLIT'.",
                code="VALIDATION_ERROR",
                status_code=422,
                details={"field": "item_selections"},
            )

        all_sq_item_ids = [int(sel["supplier_quote_item_id"]) for sel in item_selections]
        sq_items_rows = list(
            db.execute(
                select(SupplierQuoteItem).where(SupplierQuoteItem.id.in_(all_sq_item_ids))
            ).scalars()
        )
        sq_items_by_id = {sqi.id: sqi for sqi in sq_items_rows}

        seen_case_item_ids: set[int] = set()
        for sel in item_selections:
            ci_id = int(sel["case_item_id"])
            sqi_id = int(sel["supplier_quote_item_id"])
            if ci_id in seen_case_item_ids:
                raise ValidationError(
                    f"Duplicate selection provided for case_item_id {ci_id}.",
                    code="VALIDATION_ERROR",
                    status_code=422,
                    details={"case_item_id": ci_id},
                )
            seen_case_item_ids.add(ci_id)

            ci = case_items_by_id.get(ci_id)
            if ci is None:
                raise NotFoundError(
                    f"Case item {ci_id} does not belong to case {case.case_no}.",
                    details={"case_id": case.id, "case_item_id": ci_id},
                )
            if ci.fulfillment_source != "PROCUREMENT":
                raise ValidationError(
                    f"Case item {ci_id} is fulfilled from '{ci.fulfillment_source}' and cannot "
                    "be assigned to a supplier in SPLIT selection.",
                    code="NON_PROCUREMENT_ITEM",
                    status_code=422,
                    details={
                        "case_item_id": ci.id,
                        "fulfillment_source": ci.fulfillment_source,
                    },
                )
            sqi = sq_items_by_id.get(sqi_id)
            if sqi is None or sqi.supplier_quote_id not in quotes_by_id:
                raise NotFoundError(
                    f"Supplier quote item {sqi_id} does not belong to case {case.case_no}.",
                    details={"case_id": case.id, "supplier_quote_item_id": sqi_id},
                )
            if sqi.case_item_id != ci.id:
                raise ValidationError(
                    f"Supplier quote item {sqi_id} is not quoted for case_item_id {ci.id}.",
                    code="VALIDATION_ERROR",
                    status_code=422,
                    details={
                        "case_item_id": ci.id,
                        "supplier_quote_item_id": sqi_id,
                    },
                )
            unit_cost = q2(sqi.unit_price)
            if unit_cost <= Decimal("0.00"):
                raise ValidationError(
                    f"Supplier quote item {sqi_id} has non-positive unit price.",
                    code="VALIDATION_ERROR",
                    status_code=422,
                    details={"supplier_quote_item_id": sqi_id},
                )

            parent_quote = quotes_by_id[sqi.supplier_quote_id]
            line_cost = (unit_cost * Decimal(ci.quantity)).quantize(
                DECIMAL_2, rounding=ROUND_HALF_UP
            )
            ci.confirmed_unit_cost = unit_cost
            ci.selected_supplier_id = parent_quote.erp_supplier_id
            ci.selected_quote_item_id = sqi.id
            db.add(ci)

            selected_quote_ids.add(parent_quote.id)
            if parent_quote.erp_supplier_code:
                selected_supplier_codes.add(parent_quote.erp_supplier_code)
            selected_total_cost = (selected_total_cost + line_cost).quantize(
                DECIMAL_2, rounding=ROUND_HALF_UP
            )

        missing_ids = sorted(required_ids - seen_case_item_ids)
        if missing_ids:
            raise ValidationError(
                "SPLIT selection must cover every required procurement item in the case.",
                code="INCOMPLETE_SUPPLIER_SELECTION",
                status_code=422,
                details={"missing_case_item_ids": missing_ids},
            )

        case.selection_mode = "SPLIT"
        distinct_supplier_ids = {
            quotes_by_id[qid].erp_supplier_id for qid in selected_quote_ids
        }
        case.selected_supplier_id = (
            next(iter(distinct_supplier_ids)) if len(distinct_supplier_ids) == 1 else None
        )
    else:
        raise ValidationError(
            f"Unsupported selection_mode '{selection_mode}'.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"selection_mode": selection_mode},
        )

    for q in all_quotes:
        if q.id in selected_quote_ids:
            q.is_selected = True
            q.selected_by = current_user.id
            q.selected_at = now_utc
        else:
            q.is_selected = False
            q.selected_by = None
            q.selected_at = None
        db.add(q)

    # Mark corresponding SupplierRfqs as QUOTED when a quote has been received & selected
    selected_erp_sup_ids = {quotes_by_id[qid].erp_supplier_id for qid in selected_quote_ids}
    if selected_erp_sup_ids:
        srfqs = list(
            db.execute(
                select(SupplierRfq).where(
                    SupplierRfq.case_id == case.id,
                    SupplierRfq.erp_supplier_id.in_(selected_erp_sup_ids),
                    SupplierRfq.status.in_(("DRAFT", "SENT_CONFIRMED", "OVERDUE")),
                )
            ).scalars()
        )
        for srfq in srfqs:
            srfq.status = "QUOTED"
            db.add(srfq)

    db.add(case)
    db.commit()

    # Best-effort push of confirmed supplier unit costs to Mock ERP purchase price history.
    purchase_price_recorded_to_erp = False
    if erp_client is not None and required_case_items:
        sup_code_by_id: dict[int, str] = {}
        for q in all_quotes:
            if q.erp_supplier_code:
                sup_code_by_id[q.erp_supplier_id] = q.erp_supplier_code

        all_recorded = True
        for ci in required_case_items:
            prod = products_by_id.get(ci.product_cache_id) if ci.product_cache_id else None
            sup_id = ci.selected_supplier_id
            sup_code = (
                sup_code_by_id.get(sup_id)
                if sup_id is not None and sup_id in sup_code_by_id
                else (f"SUP-{sup_id:03d}" if sup_id is not None else None)
            )
            if prod is None or ci.confirmed_unit_cost is None or not sup_code:
                all_recorded = False
                continue

            price_req: dict[str, Any] = {
                "part_number": prod.part_number,
                "erp_supplier_code": sup_code,
                "unit_price": format_money(ci.confirmed_unit_cost),
                "currency": "USD",
            }
            log_req_payload: dict[str, object] = {
                **price_req,
                "case_id": case.id,
                "case_item_id": ci.id,
            }
            started = time.perf_counter()
            try:
                price_resp = erp_client.record_purchase_price(price_req)
                duration_ms = int((time.perf_counter() - started) * 1000)
                db.add(
                    ErpSyncLog(
                        sync_type="PRICE_HISTORY_UPDATE",
                        direction="PUSH",
                        entity_type="RFQ_CASE_ITEM",
                        entity_id=ci.id,
                        idempotency_key=None,
                        request_payload=log_req_payload,
                        response_payload=price_resp,
                        http_status=201,
                        status="SUCCESS",
                        retry_count=0,
                        error_message=None,
                        duration_ms=duration_ms,
                        triggered_by=current_user.id,
                    )
                )
            except (ErpUpstreamError, AppError) as exc:
                all_recorded = False
                duration_ms = (
                    exc.duration_ms
                    if isinstance(exc, ErpUpstreamError) and exc.duration_ms is not None
                    else int((time.perf_counter() - started) * 1000)
                )
                http_status = exc.http_status if isinstance(exc, ErpUpstreamError) else None
                resp_payload = (
                    exc.upstream_body
                    if isinstance(exc, ErpUpstreamError) and isinstance(exc.upstream_body, dict)
                    else None
                )
                db.add(
                    ErpSyncLog(
                        sync_type="PRICE_HISTORY_UPDATE",
                        direction="PUSH",
                        entity_type="RFQ_CASE_ITEM",
                        entity_id=ci.id,
                        idempotency_key=None,
                        request_payload=log_req_payload,
                        response_payload=resp_payload,
                        http_status=http_status,
                        status="FAILED",
                        retry_count=0,
                        error_message=exc.message,
                        duration_ms=duration_ms,
                        triggered_by=current_user.id,
                    )
                )
        db.commit()
        purchase_price_recorded_to_erp = all_recorded

    selected_code = (
        next(iter(selected_supplier_codes)) if len(selected_supplier_codes) == 1 else None
    )
    return {
        "case_id": case.id,
        "selection_mode": selection_mode,
        "selected_erp_supplier_code": selected_code,
        "selected_total_cost": format_money(selected_total_cost),
        "purchase_price_recorded_to_erp": purchase_price_recorded_to_erp,
        "ready_for_quotation": True,
    }
