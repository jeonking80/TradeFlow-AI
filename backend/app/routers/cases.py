"""RFQ case workflow, inventory, SRFQ, supplier quotes, order/cancel, and email drafts router."""

from __future__ import annotations

import logging
import math
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import (
    AppError,
    ConflictError,
    InvalidStateTransitionError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from app.core.security import get_current_user
from app.core.state_machine import (
    TERMINAL_STATES,
    get_clarification_resume_status,
    validate_case_transition,
)
from app.db import get_db
from app.models.agent import AgentRun, AgentToolCall, EmailDraft, PendingClarification
from app.models.cases import Document, RfqCase, RfqCaseItem
from app.models.enums import CaseStatus, ClarificationStatus, QuotationStatus, SupplierRfqStatus
from app.models.master import Customer, ProductCache, ProductTradeMeta, User
from app.models.operations import ErpSyncLog
from app.models.procurement import SupplierQuote, SupplierQuoteItem, SupplierRfq
from app.models.trade_docs import (
    CommercialInvoice,
    PurchaseOrder,
    PurchaseOrderItem,
    Quotation,
    QuotationItem,
)
from app.routers.invoices import serialize_invoice
from app.routers.purchase_orders import load_po_sync_metadata, serialize_purchase_order
from app.routers.quotations import serialize_quotation
from app.schemas.agent import AgentToolCallResponse
from app.schemas.cases import (
    CancelCaseRequest,
    CancelCaseResponse,
    CaseAgentRunSummary,
    CaseClarificationSummary,
    CaseCreateRequest,
    CaseDetailResponse,
    CaseDocumentSummary,
    CaseItemResponse,
    CaseListItem,
    CaseListResponse,
    CaseUpdateRequest,
    ClarificationAnswerRequest,
    ClarificationAnswerResponse,
    ConfirmOrderResponse,
    EmailDraftCreateRequest,
    EmailDraftListResponse,
    EmailDraftResponse,
    InventoryCheckItemResponse,
    InventoryCheckResponse,
    OriginMismatchEntry,
    SrfqCreateRequest,
    SrfqCreateResponse,
    SrfqItem,
    SrfqUpdateRequest,
    SrfqUpdateResponse,
    SupplierQuoteCompareEntryResponse,
    SupplierQuoteCompareItemResponse,
    SupplierQuoteCompareResponse,
    SupplierQuoteListResponse,
    SupplierQuoteSelectRequest,
    SupplierQuoteSelectResponse,
)
from app.services.agent_service import (
    AgentLlmDriver,
    get_agent_llm_driver,
    resume_agent_run,
)
from app.services.comparison_service import compare_supplier_quotes, select_supplier_quote
from app.services.email_draft_service import create_email_draft
from app.services.erp_client import ErpClient, ErpUpstreamError, get_erp_client
from app.services.extraction_service import (
    DocumentExtractionService,
    get_extraction_service,
    is_non_fob_incoterms,
)
from app.services.pdf_service import generate_srfq_pdf, pdf_content_disposition
from app.services.pricing_service import (
    DEFAULT_SUPPLIER_QUOTE_DUE_DAYS,
    classify_line_inventory,
    format_money,
    format_money_optional,
    generate_case_no,
    generate_srfq_no,
    get_setting_int,
    is_postgresql,
    q2,
)
from app.services.rag_service import EmbeddingDriver, get_embedding_driver

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/cases", tags=["cases"])

_BLOCKED_CASE_UPDATE_STATUSES: frozenset[CaseStatus] = frozenset(
    {
        CaseStatus.APPROVED,
        CaseStatus.ORDERED,
        CaseStatus.INVOICED,
        CaseStatus.CANCELLED,
    }
)

_BLOCKED_INVENTORY_STATUSES: frozenset[CaseStatus] = frozenset(
    {
        CaseStatus.QUOTATION_PENDING_APPROVAL,
        CaseStatus.APPROVED,
        CaseStatus.ORDERED,
        CaseStatus.INVOICED,
        CaseStatus.CANCELLED,
    }
)

_BLOCKED_SRFQ_UPDATE_CASE_STATUSES: frozenset[CaseStatus] = frozenset(
    {
        CaseStatus.APPROVED,
        CaseStatus.ORDERED,
        CaseStatus.INVOICED,
        CaseStatus.CANCELLED,
    }
)


def _get_case_or_404(db: Session, case_id: int) -> RfqCase:
    case = db.execute(select(RfqCase).where(RfqCase.id == case_id)).scalar_one_or_none()
    if case is None:
        raise NotFoundError(f"RFQ case {case_id} was not found.", details={"case_id": case_id})
    return case


def _serialize_srfq(srfq: SupplierRfq) -> SrfqItem:
    return SrfqItem(
        id=srfq.id,
        srfq_no=srfq.srfq_no,
        case_id=srfq.case_id,
        erp_supplier_id=srfq.erp_supplier_id,
        erp_supplier_code=srfq.erp_supplier_code,
        supplier_name=srfq.supplier_name,
        status=srfq.status,
        due_date=srfq.due_date,
        sent_confirmed_by=srfq.sent_confirmed_by,
        sent_confirmed_at=srfq.sent_confirmed_at,
        created_at=srfq.created_at,
    )


def _build_supplier_quotes_entries(
    db: Session,
    *,
    case_id: int,
    case_items_by_id: dict[int, RfqCaseItem],
    products_by_id: dict[int, ProductCache],
    trade_meta_by_product_id: dict[int, ProductTradeMeta],
) -> list[SupplierQuoteCompareEntryResponse]:
    quotes = list(
        db.execute(
            select(SupplierQuote)
            .where(SupplierQuote.case_id == case_id)
            .order_by(
                SupplierQuote.comparison_rank.asc().nulls_last(),
                SupplierQuote.received_at.asc(),
                SupplierQuote.id.asc(),
            )
        ).scalars()
    )
    if not quotes:
        return []

    quote_items = list(
        db.execute(
            select(SupplierQuoteItem)
            .where(SupplierQuoteItem.supplier_quote_id.in_([q.id for q in quotes]))
            .order_by(SupplierQuoteItem.id.asc())
        ).scalars()
    )
    items_by_quote: dict[int, list[SupplierQuoteItem]] = {q.id: [] for q in quotes}
    for sqi in quote_items:
        items_by_quote.setdefault(sqi.supplier_quote_id, []).append(sqi)

    entries: list[SupplierQuoteCompareEntryResponse] = []
    for sq in quotes:
        sq_items = items_by_quote.get(sq.id, [])
        sq_items.sort(
            key=lambda i: (
                case_items_by_id[i.case_item_id].line_no
                if i.case_item_id in case_items_by_id
                else 9999,
                i.id,
            )
        )
        mismatches: list[OriginMismatchEntry] = []
        serialized_items: list[SupplierQuoteCompareItemResponse] = []
        for sqi in sq_items:
            ci = case_items_by_id.get(sqi.case_item_id)
            pid = sqi.product_cache_id or (ci.product_cache_id if ci else None)
            prod = products_by_id.get(pid) if pid else None
            meta = trade_meta_by_product_id.get(pid) if pid else None
            part_no = (
                prod.part_number
                if prod
                else (ci.raw_part_number if ci and ci.raw_part_number else "UNKNOWN")
            )
            if sqi.origin_mismatch_flag:
                mismatches.append(
                    OriginMismatchEntry(
                        part_number=part_no,
                        master_origin=meta.origin_country if meta else "",
                        quoted_origin=sqi.quoted_origin or "",
                    )
                )
            serialized_items.append(
                SupplierQuoteCompareItemResponse(
                    supplier_quote_item_id=sqi.id,
                    case_item_id=sqi.case_item_id,
                    part_number=part_no,
                    quantity=sqi.quantity,
                    unit_price=format_money(sqi.unit_price),
                    line_total=format_money(sqi.line_total),
                    quoted_origin=sqi.quoted_origin,
                    origin_mismatch_flag=bool(sqi.origin_mismatch_flag),
                )
            )

        entries.append(
            SupplierQuoteCompareEntryResponse(
                supplier_quote_id=sq.id,
                erp_supplier_id=sq.erp_supplier_id,
                erp_supplier_code=sq.erp_supplier_code,
                supplier_name=sq.supplier_name,
                is_complete=bool(sq.is_complete_quote),
                is_selected=bool(sq.is_selected),
                total_cost=format_money(sq.total_amount),
                lead_time_days=sq.lead_time_days,
                rank=sq.comparison_rank,
                is_recommended=bool(sq.is_recommended),
                origin_mismatches=mismatches,
                items=serialized_items,
            )
        )
    return entries


def _build_case_detail(db: Session, case: RfqCase) -> CaseDetailResponse:
    customer = (
        db.execute(select(Customer).where(Customer.id == case.customer_id)).scalar_one_or_none()
        if case.customer_id is not None
        else None
    )
    case_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case.id)
            .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
        ).scalars()
    )
    case_items_by_id = {ci.id: ci for ci in case_items}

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

    # Resolve selected quote & supplier info for each item
    quote_item_ids = {
        ci.selected_quote_item_id for ci in case_items if ci.selected_quote_item_id is not None
    }
    sqi_to_quote_id: dict[int, int] = {}
    if quote_item_ids:
        for sqi_id, sq_id in db.execute(
            select(SupplierQuoteItem.id, SupplierQuoteItem.supplier_quote_id).where(
                SupplierQuoteItem.id.in_(quote_item_ids)
            )
        ).all():
            sqi_to_quote_id[int(sqi_id)] = int(sq_id)

    supplier_info_by_id: dict[int, tuple[str | None, str]] = {}
    for sq in db.execute(select(SupplierQuote).where(SupplierQuote.case_id == case.id)).scalars():
        supplier_info_by_id[sq.erp_supplier_id] = (sq.erp_supplier_code, sq.supplier_name)
    for prod in products_by_id.values():
        for entry in list(prod.suppliers_json or []):
            if isinstance(entry, dict) and isinstance(entry.get("erp_supplier_id"), int):
                sid = int(entry["erp_supplier_id"])
                if sid not in supplier_info_by_id:
                    code = str(entry.get("erp_supplier_code") or "").strip() or None
                    name = str(entry.get("supplier_name") or "").strip()
                    supplier_info_by_id[sid] = (code, name)

    items_dto: list[CaseItemResponse] = []
    for ci in case_items:
        prod = products_by_id.get(ci.product_cache_id) if ci.product_cache_id else None
        meta = trade_meta_by_product_id.get(ci.product_cache_id) if ci.product_cache_id else None
        selected_sq_id = (
            sqi_to_quote_id.get(ci.selected_quote_item_id) if ci.selected_quote_item_id else None
        )
        sup_code: str | None = None
        sup_name: str | None = None
        if ci.selected_supplier_id is not None and ci.selected_supplier_id in supplier_info_by_id:
            sup_code, sup_name = supplier_info_by_id[ci.selected_supplier_id]
        items_dto.append(
            CaseItemResponse(
                id=ci.id,
                line_no=ci.line_no,
                raw_part_number=ci.raw_part_number,
                raw_description=ci.raw_product_name,
                quantity=ci.quantity,
                unit=ci.unit,
                product_cache_id=ci.product_cache_id,
                matched_part_number=prod.part_number if prod else None,
                matched_product_name=prod.product_name if prod else None,
                hs_code=meta.hs_code if meta else None,
                origin_country=meta.origin_country if meta else None,
                fulfillment_source=ci.fulfillment_source,
                erp_available_qty=ci.erp_available_qty,
                confirmed_unit_cost=format_money_optional(ci.confirmed_unit_cost),
                selected_supplier_quote_id=selected_sq_id,
                selected_erp_supplier_id=ci.selected_supplier_id,
                selected_erp_supplier_code=sup_code,
                selected_supplier_name=sup_name,
            )
        )

    docs = list(
        db.execute(
            select(Document)
            .where(Document.case_id == case.id)
            .order_by(Document.created_at.desc(), Document.id.desc())
        ).scalars()
    )
    clarifications = list(
        db.execute(
            select(PendingClarification)
            .where(PendingClarification.case_id == case.id)
            .order_by(PendingClarification.created_at.desc(), PendingClarification.id.desc())
        ).scalars()
    )
    srfqs = list(
        db.execute(
            select(SupplierRfq)
            .where(SupplierRfq.case_id == case.id)
            .order_by(SupplierRfq.created_at.asc(), SupplierRfq.id.asc())
        ).scalars()
    )
    supplier_quotes = _build_supplier_quotes_entries(
        db,
        case_id=case.id,
        case_items_by_id=case_items_by_id,
        products_by_id=products_by_id,
        trade_meta_by_product_id=trade_meta_by_product_id,
    )

    quotations = list(
        db.execute(
            select(Quotation)
            .where(Quotation.case_id == case.id)
            .order_by(Quotation.version.desc(), Quotation.id.desc())
        ).scalars()
    )
    quo_items_map: dict[int, list[QuotationItem]] = {q.id: [] for q in quotations}
    if quotations:
        for qi in db.execute(
            select(QuotationItem)
            .where(QuotationItem.quotation_id.in_([q.id for q in quotations]))
            .order_by(QuotationItem.line_no.asc())
        ).scalars():
            quo_items_map.setdefault(qi.quotation_id, []).append(qi)
    quo_no_by_id = {q.id: q.quotation_no for q in quotations}

    pos = list(
        db.execute(
            select(PurchaseOrder)
            .where(PurchaseOrder.case_id == case.id)
            .order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc())
        ).scalars()
    )
    po_items_map: dict[int, list[PurchaseOrderItem]] = {po.id: [] for po in pos}
    if pos:
        for poi in db.execute(
            select(PurchaseOrderItem)
            .where(PurchaseOrderItem.purchase_order_id.in_([po.id for po in pos]))
            .order_by(PurchaseOrderItem.line_no.asc())
        ).scalars():
            po_items_map.setdefault(poi.purchase_order_id, []).append(poi)
    po_error_by_id, po_price_recorded_by_id = load_po_sync_metadata(db, pos)

    invoices = list(
        db.execute(
            select(CommercialInvoice)
            .where(CommercialInvoice.case_id == case.id)
            .order_by(CommercialInvoice.issued_at.desc(), CommercialInvoice.id.desc())
        ).scalars()
    )
    email_drafts = list(
        db.execute(
            select(EmailDraft)
            .where(EmailDraft.case_id == case.id)
            .order_by(EmailDraft.created_at.desc(), EmailDraft.id.desc())
        ).scalars()
    )
    agent_runs = list(
        db.execute(
            select(AgentRun)
            .where(AgentRun.case_id == case.id)
            .order_by(AgentRun.started_at.desc(), AgentRun.id.desc())
        ).scalars()
    )
    tool_calls_by_run: dict[int, list[AgentToolCall]] = {ar.id: [] for ar in agent_runs}
    if agent_runs:
        for tc in db.execute(
            select(AgentToolCall)
            .where(AgentToolCall.agent_run_id.in_([ar.id for ar in agent_runs]))
            .order_by(
                AgentToolCall.agent_run_id.asc(),
                AgentToolCall.step_no.asc(),
                AgentToolCall.id.asc(),
            )
        ).scalars():
            tool_calls_by_run.setdefault(tc.agent_run_id, []).append(tc)

    return CaseDetailResponse(
        id=case.id,
        case_no=case.case_no,
        status=case.status.value,
        previous_status=case.previous_status.value if case.previous_status else None,
        customer_id=case.customer_id,
        customer_name=customer.company_name if customer else case.raw_customer_name,
        customer_country=customer.country if customer else None,
        customer_payment_terms=customer.default_payment_terms if customer else None,
        incoterms=case.incoterms,
        port_of_loading=case.port_of_loading,
        port_of_discharge=case.port_of_discharge,
        requested_delivery_days=case.requested_delivery_days,
        requested_delivery_text=case.requested_delivery_text,
        requires_manual_surcharge=bool(case.requires_manual_surcharge),
        surcharge_amount=format_money(case.surcharge_amount),
        surcharge_note=case.surcharge_note,
        surcharge_confirmed=bool(case.surcharge_confirmed),
        selection_mode=case.selection_mode,
        cancel_reason=case.cancel_reason,
        cancelled_at=case.cancelled_at,
        created_at=case.created_at,
        updated_at=case.updated_at,
        items=items_dto,
        documents=[
            CaseDocumentSummary(
                id=d.id,
                document_type=d.document_type.value,
                original_filename=d.original_filename,
                extraction_method=d.extraction_method,
                ocr_confidence=format_money_optional(d.ocr_confidence),
                is_uncertain=bool(d.is_uncertain),
                review_status=d.review_status,
                injection_warning=bool(d.injection_warning),
                created_at=d.created_at,
            )
            for d in docs
        ],
        clarifications=[
            CaseClarificationSummary(
                id=c.id,
                case_id=c.case_id,
                clarification_type=c.clarification_type,
                target_case_item_id=c.target_case_item_id,
                question_text=c.question_text,
                options_json=list(c.options_json or []),
                status=c.status,
                response_json=c.response_json,
                resolved_by=c.resolved_by,
                resolved_at=c.resolved_at,
                created_at=c.created_at,
            )
            for c in clarifications
        ],
        supplier_rfqs=[_serialize_srfq(s) for s in srfqs],
        supplier_quotes=supplier_quotes,
        quotations=[serialize_quotation(q, quo_items_map.get(q.id, [])) for q in quotations],
        purchase_orders=[
            serialize_purchase_order(
                po,
                po_items_map.get(po.id, []),
                erp_error_message=po_error_by_id.get(po.id),
                purchase_price_recorded_to_erp=po_price_recorded_by_id.get(po.id, False),
            )
            for po in pos
        ],
        invoices=[
            serialize_invoice(
                inv,
                quotation_no=quo_no_by_id.get(inv.quotation_id, ""),
                case_status=case.status.value,
            )
            for inv in invoices
        ],
        email_drafts=[EmailDraftResponse.model_validate(ed) for ed in email_drafts],
        agent_runs=[
            CaseAgentRunSummary(
                id=ar.id,
                case_id=ar.case_id,
                resumed_from_run_id=ar.resumed_from_run_id,
                trigger_source=ar.trigger_source,
                run_status=ar.run_status,
                stop_reason=ar.stop_reason,
                start_case_status=ar.start_case_status.value if ar.start_case_status else None,
                end_case_status=ar.end_case_status.value if ar.end_case_status else None,
                summary_message=ar.summary_message,
                error_message=ar.error_message,
                step_count=ar.step_count,
                llm_model=ar.llm_model,
                total_tokens=ar.total_tokens,
                started_at=ar.started_at,
                finished_at=ar.finished_at,
                tool_calls=[
                    AgentToolCallResponse.model_validate(tc)
                    for tc in tool_calls_by_run.get(ar.id, [])
                ],
            )
            for ar in agent_runs
        ],
    )


@router.get("", response_model=CaseListResponse)
def list_cases(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status_filter: CaseStatus | None = Query(default=None, alias="status"),
    customer_id: int | None = Query(default=None, ge=1),
    q: str | None = Query(default=None, max_length=200),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CaseListResponse:
    """List RFQ cases with pagination, status/customer filtering, and search."""
    stmt = select(RfqCase).outerjoin(Customer, Customer.id == RfqCase.customer_id)
    if status_filter is not None:
        stmt = stmt.where(RfqCase.status == status_filter)
    if customer_id is not None:
        stmt = stmt.where(RfqCase.customer_id == customer_id)

    q_clean = q.strip() if q else ""
    if q_clean:
        pattern = f"%{q_clean}%"
        stmt = stmt.where(
            or_(
                RfqCase.case_no.ilike(pattern),
                RfqCase.raw_customer_name.ilike(pattern),
                Customer.company_name.ilike(pattern),
                RfqCase.incoterms.ilike(pattern),
                RfqCase.port_of_discharge.ilike(pattern),
            )
        )

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    cases = list(
        db.execute(
            stmt.order_by(RfqCase.created_at.desc(), RfqCase.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )

    case_ids = [c.id for c in cases]
    customer_ids = {c.customer_id for c in cases if c.customer_id is not None}

    customer_name_map: dict[int, str] = {}
    if customer_ids:
        for cid, cname in db.execute(
            select(Customer.id, Customer.company_name).where(Customer.id.in_(customer_ids))
        ).all():
            customer_name_map[int(cid)] = str(cname)

    item_count_map: dict[int, int] = {}
    if case_ids:
        for cid, cnt in db.execute(
            select(RfqCaseItem.case_id, func.count(RfqCaseItem.id))
            .where(RfqCaseItem.case_id.in_(case_ids))
            .group_by(RfqCaseItem.case_id)
        ).all():
            item_count_map[int(cid)] = int(cnt)

    latest_quo_map: dict[int, Quotation] = {}
    if case_ids:
        for quo in db.execute(
            select(Quotation)
            .where(Quotation.case_id.in_(case_ids))
            .order_by(Quotation.case_id.asc(), Quotation.version.desc(), Quotation.id.desc())
        ).scalars():
            latest_quo_map.setdefault(quo.case_id, quo)

    list_items: list[CaseListItem] = []
    for c in cases:
        latest_q = latest_quo_map.get(c.id)
        list_items.append(
            CaseListItem(
                id=c.id,
                case_no=c.case_no,
                status=c.status.value,
                previous_status=c.previous_status.value if c.previous_status else None,
                customer_id=c.customer_id,
                customer_name=(
                    customer_name_map.get(c.customer_id)
                    if c.customer_id is not None
                    else c.raw_customer_name
                ),
                incoterms=c.incoterms,
                port_of_loading=c.port_of_loading,
                port_of_discharge=c.port_of_discharge,
                requested_delivery_days=c.requested_delivery_days,
                requires_manual_surcharge=bool(c.requires_manual_surcharge),
                surcharge_amount=format_money(c.surcharge_amount),
                surcharge_confirmed=bool(c.surcharge_confirmed),
                selection_mode=c.selection_mode,
                item_count=item_count_map.get(c.id, 0),
                latest_quotation_no=latest_q.quotation_no if latest_q else None,
                latest_quotation_status=latest_q.status if latest_q else None,
                latest_grand_total=(
                    format_money(latest_q.grand_total) if latest_q else None
                ),
                created_at=c.created_at,
                updated_at=c.updated_at,
            )
        )

    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return CaseListResponse(
        items=list_items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=CaseDetailResponse, status_code=status.HTTP_201_CREATED)
def create_case(
    payload: CaseCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CaseDetailResponse:
    """Manually create a new RFQ case with line items."""
    customer: Customer | None = None
    if payload.customer_id is not None:
        customer = db.execute(
            select(Customer).where(Customer.id == payload.customer_id)
        ).scalar_one_or_none()
        if customer is None:
            raise NotFoundError(
                f"Customer {payload.customer_id} was not found.",
                details={"customer_id": payload.customer_id},
            )
    elif payload.customer_name and payload.customer_name.strip():
        customer = db.execute(
            select(Customer).where(
                func.lower(Customer.company_name) == payload.customer_name.strip().lower(),
                Customer.status == "ACTIVE",
            )
        ).scalar_one_or_none()

    incoterms = payload.incoterms.strip()
    requires_manual_surcharge = is_non_fob_incoterms(incoterms)
    case = RfqCase(
        case_no=generate_case_no(db),
        customer_id=customer.id if customer else None,
        raw_customer_name=(
            customer.company_name
            if customer
            else (payload.customer_name.strip() if payload.customer_name else None)
        ),
        status=CaseStatus.RECEIVED,
        incoterms=incoterms,
        port_of_loading=payload.port_of_loading.strip(),
        port_of_discharge=(
            payload.port_of_discharge.strip() if payload.port_of_discharge else None
        ),
        requested_delivery_days=payload.requested_delivery_days,
        requested_delivery_text=payload.requested_delivery_text,
        requires_manual_surcharge=requires_manual_surcharge,
        surcharge_amount=q2(payload.surcharge_amount),
        surcharge_note=payload.surcharge_note,
        surcharge_confirmed=(
            bool(payload.surcharge_confirmed) if requires_manual_surcharge else True
        ),
        assigned_to=current_user.id,
    )
    db.add(case)
    db.flush()

    seen_lines: set[int] = set()
    next_line = 1
    for item_in in payload.items:
        line_no = item_in.line_no
        if line_no is None or line_no in seen_lines:
            while next_line in seen_lines:
                next_line += 1
            line_no = next_line
        seen_lines.add(line_no)

        matched_prod: ProductCache | None = None
        if item_in.product_cache_id is not None:
            matched_prod = db.execute(
                select(ProductCache).where(ProductCache.id == item_in.product_cache_id)
            ).scalar_one_or_none()
            if matched_prod is None:
                raise NotFoundError(
                    f"Product {item_in.product_cache_id} was not found.",
                    details={"product_cache_id": item_in.product_cache_id},
                )
        elif item_in.raw_part_number and item_in.raw_part_number.strip():
            matched_prod = db.execute(
                select(ProductCache).where(
                    func.upper(func.trim(ProductCache.part_number))
                    == item_in.raw_part_number.strip().upper()
                )
            ).scalar_one_or_none()

        raw_part = (
            item_in.raw_part_number.strip()
            if item_in.raw_part_number and item_in.raw_part_number.strip()
            else (matched_prod.part_number if matched_prod else None)
        )
        raw_desc = (
            item_in.raw_description.strip()
            if item_in.raw_description and item_in.raw_description.strip()
            else (matched_prod.product_name if matched_prod else (raw_part or f"Item {line_no}"))
        )
        db.add(
            RfqCaseItem(
                case_id=case.id,
                line_no=line_no,
                raw_product_name=raw_desc[:255],
                raw_part_number=raw_part[:100] if raw_part else None,
                product_cache_id=matched_prod.id if matched_prod else None,
                quantity=item_in.quantity,
                unit=item_in.unit.strip()[:20] or "EA",
                fulfillment_source="PENDING",
            )
        )

    db.commit()
    db.refresh(case)
    return _build_case_detail(db, case)


@router.get("/{case_id}", response_model=CaseDetailResponse)
def get_case_detail(
    case_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CaseDetailResponse:
    """Return full unified trade case view including items, documents, SRFQs, quotes, and docs."""
    case = _get_case_or_404(db, case_id)
    return _build_case_detail(db, case)


@router.patch("/{case_id}", response_model=CaseDetailResponse)
def update_case(
    case_id: int,
    payload: CaseUpdateRequest,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CaseDetailResponse:
    """Update case trade terms (incoterms, ports, manual surcharge, delivery)."""
    case = _get_case_or_404(db, case_id)
    if case.status in _BLOCKED_CASE_UPDATE_STATUSES:
        raise InvalidStateTransitionError(
            f"Cannot update case {case.case_no} in '{case.status.value}' status.",
            details={
                "case_id": case.id,
                "current_status": case.status.value,
                "blocked_statuses": sorted(s.value for s in _BLOCKED_CASE_UPDATE_STATUSES),
            },
        )

    if payload.customer_id is not None:
        if (
            case.status == CaseStatus.QUOTATION_PENDING_APPROVAL
            and payload.customer_id != case.customer_id
        ):
            raise InvalidStateTransitionError(
                f"Cannot change customer_id while case {case.case_no} is in "
                f"'{case.status.value}' status.",
                details={"case_id": case.id, "current_status": case.status.value},
            )
        customer = db.execute(
            select(Customer).where(Customer.id == payload.customer_id)
        ).scalar_one_or_none()
        if customer is None:
            raise NotFoundError(
                f"Customer {payload.customer_id} was not found.",
                details={"customer_id": payload.customer_id},
            )
        if customer.status == "INACTIVE":
            raise ConflictError(
                f"Customer '{customer.company_name}' is INACTIVE and cannot be assigned to a case.",
                code="CUSTOMER_NOT_ACTIVE",
                details={"customer_id": customer.id, "customer_status": customer.status},
            )
        if customer.status != "ACTIVE" and case.status != CaseStatus.RECEIVED:
            raise ConflictError(
                f"Customer '{customer.company_name}' ({customer.status}) must be ACTIVE to be "
                f"assigned to a case in '{case.status.value}' status.",
                code="CUSTOMER_NOT_ACTIVE",
                details={
                    "customer_id": customer.id,
                    "customer_status": customer.status,
                    "case_status": case.status.value,
                },
            )
        case.customer_id = customer.id
        case.raw_customer_name = customer.company_name

    if payload.incoterms is not None:
        new_incoterms = payload.incoterms.strip()
        was_non_fob = bool(case.requires_manual_surcharge)
        now_non_fob = is_non_fob_incoterms(new_incoterms)
        case.incoterms = new_incoterms
        case.requires_manual_surcharge = now_non_fob
        if now_non_fob and not was_non_fob and payload.surcharge_confirmed is None:
            case.surcharge_confirmed = False

    if payload.port_of_loading is not None:
        case.port_of_loading = payload.port_of_loading.strip()
    if payload.port_of_discharge is not None:
        case.port_of_discharge = payload.port_of_discharge.strip() or None
    if payload.requested_delivery_days is not None:
        case.requested_delivery_days = payload.requested_delivery_days
    if payload.requested_delivery_text is not None:
        case.requested_delivery_text = payload.requested_delivery_text.strip() or None
    if payload.surcharge_amount is not None:
        case.surcharge_amount = q2(payload.surcharge_amount)
    if payload.surcharge_note is not None:
        case.surcharge_note = payload.surcharge_note
    if payload.surcharge_confirmed is not None:
        case.surcharge_confirmed = bool(payload.surcharge_confirmed)

    db.add(case)
    db.commit()
    db.refresh(case)
    return _build_case_detail(db, case)


@router.post("/{case_id}/check-inventory", response_model=InventoryCheckResponse)
def check_case_inventory(
    case_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> InventoryCheckResponse:
    """Query Mock ERP inventory per line item and classify INVENTORY vs PROCUREMENT.

    Strictly forbids partial shipment: when available_qty < requested_qty, the full
    requested quantity is classified as PROCUREMENT.
    """
    case = _get_case_or_404(db, case_id)
    if case.status in _BLOCKED_INVENTORY_STATUSES:
        raise InvalidStateTransitionError(
            f"Cannot run inventory check while case {case.case_no} is in "
            f"'{case.status.value}' status.",
            details={"case_id": case.id, "current_status": case.status.value},
        )

    case_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case.id)
            .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
        ).scalars()
    )
    if not case_items:
        raise ValidationError(
            f"Case {case.case_no} has no line items to check inventory.",
            code="NO_CASE_ITEMS",
            status_code=422,
            details={"case_id": case.id},
        )

    unmatched = [ci.line_no for ci in case_items if ci.product_cache_id is None]
    if unmatched:
        raise ValidationError(
            "All RFQ line items must be matched to catalog products before checking inventory.",
            code="UNMATCHED_PRODUCTS",
            status_code=422,
            details={"case_id": case.id, "unmatched_line_numbers": unmatched},
        )

    product_ids = {ci.product_cache_id for ci in case_items if ci.product_cache_id is not None}
    products_by_id = {
        p.id: p
        for p in db.execute(
            select(ProductCache).where(ProductCache.id.in_(product_ids))
        ).scalars()
    }

    # Fetch real-time ERP inventory per distinct product first (each call logs to erp_sync_logs)
    erp_inv_by_product_id: dict[int, dict[str, Any]] = {}
    for pid, product in products_by_id.items():
        erp_inv_by_product_id[pid] = erp_client.fetch_and_log_inventory(
            db,
            product=product,
            triggered_by=current_user.id,
        )

    # Re-load case items in current transaction after ERP log commits
    fresh_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case.id)
            .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
        ).scalars()
    )

    response_items: list[InventoryCheckItemResponse] = []
    inventory_count = 0
    procurement_count = 0

    for ci in fresh_items:
        product = products_by_id[ci.product_cache_id]  # type: ignore[index]
        inv_payload = erp_inv_by_product_id[product.id]
        available_qty = int(inv_payload.get("available_qty", 0))
        classification = classify_line_inventory(
            requested_qty=ci.quantity,
            available_qty=available_qty,
            avg_purchase_price=inv_payload.get("avg_purchase_price"),
            part_number=product.part_number,
        )

        ci.erp_available_qty = classification.available_qty
        ci.fulfillment_source = classification.fulfillment_source
        ci.confirmed_unit_cost = classification.confirmed_unit_cost
        ci.selected_supplier_id = None
        ci.selected_quote_item_id = None
        if classification.fulfillment_source == "INVENTORY":
            inventory_count += 1
        else:
            procurement_count += 1
        db.add(ci)

        response_items.append(
            InventoryCheckItemResponse(
                case_item_id=ci.id,
                line_no=ci.line_no,
                part_number=product.part_number,
                requested_qty=ci.quantity,
                available_qty=classification.available_qty,
                avg_purchase_price=format_money_optional(classification.avg_purchase_price),
                fulfillment_source=classification.fulfillment_source,
                confirmed_unit_cost=format_money_optional(classification.confirmed_unit_cost),
            )
        )

    db.commit()

    return InventoryCheckResponse(
        case_id=case.id,
        all_items_in_stock=(procurement_count == 0 and inventory_count > 0),
        inventory_item_count=inventory_count,
        procurement_item_count=procurement_count,
        items=response_items,
    )


@router.post(
    "/{case_id}/clarifications/{clarification_id}/answer",
    response_model=ClarificationAnswerResponse,
)
def answer_clarification(
    case_id: int,
    clarification_id: int,
    payload: ClarificationAnswerRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
    llm_driver: AgentLlmDriver | None = Depends(get_agent_llm_driver),
    extraction_service: DocumentExtractionService = Depends(get_extraction_service),
    embedding_driver: EmbeddingDriver | None = Depends(get_embedding_driver),
) -> ClarificationAnswerResponse:
    """Resolve a pending clarification and restore previous_status once all are resolved."""
    case = _get_case_or_404(db, case_id)
    if case.status in TERMINAL_STATES:
        raise InvalidStateTransitionError(
            f"Cannot answer clarifications for case {case.case_no} in terminal status "
            f"'{case.status.value}'.",
            details={"case_id": case.id, "current_status": case.status.value},
        )
    clar = db.execute(
        select(PendingClarification).where(
            PendingClarification.id == clarification_id,
            PendingClarification.case_id == case.id,
        )
    ).scalar_one_or_none()
    if clar is None:
        raise NotFoundError(
            f"Clarification {clarification_id} was not found for case {case.case_no}.",
            details={"case_id": case.id, "clarification_id": clarification_id},
        )
    if clar.status != ClarificationStatus.PENDING.value:
        raise ConflictError(
            f"Clarification {clarification_id} is already '{clar.status}'.",
            code="CLARIFICATION_ALREADY_RESOLVED",
            details={"clarification_id": clarification_id, "status": clar.status},
        )

    if clar.clarification_type == "NEW_CUSTOMER":
        if case.customer_id is None:
            raise ConflictError(
                f"Case {case.case_no} must be linked to an ACTIVE customer before resolving "
                "NEW_CUSTOMER clarification.",
                code="CUSTOMER_NOT_ACTIVE",
                details={"case_id": case.id, "clarification_id": clar.id},
            )
        linked_customer = db.execute(
            select(Customer).where(Customer.id == case.customer_id)
        ).scalar_one_or_none()
        if linked_customer is None or linked_customer.status != "ACTIVE":
            raise ConflictError(
                "New customer must be approved (ACTIVE) by a MANAGER before resolving "
                "NEW_CUSTOMER clarification.",
                code="CUSTOMER_NOT_ACTIVE",
                details={
                    "case_id": case.id,
                    "customer_id": case.customer_id,
                    "customer_status": linked_customer.status if linked_customer else None,
                },
            )

    # Merge top-level convenience fields and answer_payload
    ans: dict[str, Any] = dict(payload.answer_payload or {})
    if payload.selected_product_id is not None and "selected_product_id" not in ans:
        ans["selected_product_id"] = payload.selected_product_id
    if payload.product_cache_id is not None and "product_cache_id" not in ans:
        ans["product_cache_id"] = payload.product_cache_id
    if payload.selected_part_number is not None and "selected_part_number" not in ans:
        ans["selected_part_number"] = payload.selected_part_number
    if payload.part_number is not None and "part_number" not in ans:
        ans["part_number"] = payload.part_number
    if payload.supplier_codes is not None and "supplier_codes" not in ans:
        ans["supplier_codes"] = payload.supplier_codes
    if payload.selected_supplier_codes is not None and "selected_supplier_codes" not in ans:
        ans["selected_supplier_codes"] = payload.selected_supplier_codes
    if payload.note is not None and "note" not in ans:
        ans["note"] = payload.note
    if payload.confirm is not None and "confirm" not in ans:
        ans["confirm"] = payload.confirm
    if payload.confirmed is not None and "confirmed" not in ans:
        ans["confirmed"] = payload.confirmed

    # 1) Product match resolution (PRODUCT_MISMATCH)
    selected_prod_id = ans.get("selected_product_id") or ans.get("product_cache_id")
    selected_part_no = ans.get("selected_part_number") or ans.get("part_number")
    has_product_selection = (
        isinstance(selected_prod_id, int) and not isinstance(selected_prod_id, bool)
    ) or (isinstance(selected_part_no, str) and bool(selected_part_no.strip()))

    if clar.clarification_type == "PRODUCT_MISMATCH" and not has_product_selection:
        raise ValidationError(
            "Resolving PRODUCT_MISMATCH requires selected_product_id, product_cache_id, "
            "or part_number.",
            code="PRODUCT_SELECTION_REQUIRED",
            status_code=422,
            details={"case_id": case.id, "clarification_id": clar.id},
        )

    if (
        payload.resolution_type == "SELECT_PRODUCT_MATCH"
        or clar.clarification_type == "PRODUCT_MISMATCH"
        or has_product_selection
    ):
        target_ci_id = ans.get("case_item_id") or clar.target_case_item_id
        if not isinstance(target_ci_id, int):
            unmatched_items = list(
                db.execute(
                    select(RfqCaseItem).where(
                        RfqCaseItem.case_id == case.id,
                        RfqCaseItem.product_cache_id.is_(None),
                    )
                ).scalars()
            )
            if len(unmatched_items) == 1:
                target_ci_id = unmatched_items[0].id

        if isinstance(target_ci_id, int) and has_product_selection:
            ci = db.execute(
                select(RfqCaseItem).where(
                    RfqCaseItem.id == target_ci_id,
                    RfqCaseItem.case_id == case.id,
                )
            ).scalar_one_or_none()
            if ci is not None:
                prod: ProductCache | None = None
                if isinstance(selected_prod_id, int) and not isinstance(selected_prod_id, bool):
                    prod = db.execute(
                        select(ProductCache).where(ProductCache.id == selected_prod_id)
                    ).scalar_one_or_none()
                    if prod is None:
                        raise NotFoundError(
                            f"Product {selected_prod_id} was not found.",
                            details={"product_cache_id": selected_prod_id},
                        )
                elif isinstance(selected_part_no, str) and selected_part_no.strip():
                    prod = db.execute(
                        select(ProductCache).where(
                            func.upper(func.trim(ProductCache.part_number))
                            == selected_part_no.strip().upper()
                        )
                    ).scalar_one_or_none()
                    if prod is None:
                        raise NotFoundError(
                            f"Product part_number '{selected_part_no}' was not found.",
                            details={"selected_part_number": selected_part_no},
                        )
                if prod is not None:
                    # Preserve original ci.raw_part_number provenance while linking catalog product
                    ci.product_cache_id = prod.id
                    ci.unit = prod.unit or ci.unit
                    ci.is_uncertain = False
                    db.add(ci)
                    ans["selected_product_id"] = prod.id
                    ans["product_cache_id"] = prod.id
                    ans["selected_part_number"] = prod.part_number

    # 2) Supplier assignment normalization (UNREGISTERED_PRICE_OR_SUPPLIER)
    raw_sup_codes = ans.get("supplier_codes") or ans.get("selected_supplier_codes")
    normalized_supplier_codes: list[str] | None = None
    if isinstance(raw_sup_codes, list):
        normalized_supplier_codes = [
            str(code).strip().upper()
            for code in raw_sup_codes
            if isinstance(code, str) and code.strip()
        ]
        if normalized_supplier_codes:
            ans["supplier_codes"] = normalized_supplier_codes
            ans["selected_supplier_codes"] = normalized_supplier_codes

    if clar.clarification_type == "UNREGISTERED_PRICE_OR_SUPPLIER" and normalized_supplier_codes:
        # Transition target item (or PENDING items) to PROCUREMENT so resumed SRFQ succeeds
        if clar.target_case_item_id is not None:
            target_items = list(
                db.execute(
                    select(RfqCaseItem).where(
                        RfqCaseItem.id == clar.target_case_item_id,
                        RfqCaseItem.case_id == case.id,
                    )
                ).scalars()
            )
        else:
            target_items = list(
                db.execute(
                    select(RfqCaseItem).where(
                        RfqCaseItem.case_id == case.id,
                        RfqCaseItem.fulfillment_source == "PENDING",
                    )
                ).scalars()
            )
        for ci in target_items:
            ci.fulfillment_source = "PROCUREMENT"
            ci.confirmed_unit_cost = None
            db.add(ci)

    # 3) Note / confirmation normalization (ORIGIN_MISMATCH, INCOTERMS_SURCHARGE, etc.)
    effective_note = ans.get("note") or payload.comment
    effective_confirm = ans.get("confirm") if "confirm" in ans else ans.get("confirmed")

    now_utc = datetime.now(UTC)
    clar.status = ClarificationStatus.RESOLVED.value
    response_record: dict[str, Any] = {
        "resolution_type": payload.resolution_type,
        "answer_payload": ans,
        "comment": payload.comment,
    }
    if normalized_supplier_codes:
        response_record["supplier_codes"] = normalized_supplier_codes
    if effective_note is not None:
        response_record["note"] = effective_note
    if isinstance(effective_confirm, bool):
        response_record["confirm"] = effective_confirm
        response_record["confirmed"] = effective_confirm
    clar.response_json = response_record
    clar.resolved_by = current_user.id
    clar.resolved_at = now_utc
    db.add(clar)
    db.flush()

    restored_status: str | None = None
    remaining_pending = int(
        db.execute(
            select(func.count(PendingClarification.id)).where(
                PendingClarification.case_id == case.id,
                PendingClarification.status == ClarificationStatus.PENDING.value,
            )
        ).scalar_one()
    )
    if remaining_pending == 0 and case.status == CaseStatus.NEEDS_CLARIFICATION:
        target = get_clarification_resume_status(case.previous_status)
        validate_case_transition(db, case, target, actor_role=current_user.role, is_agent=False)
        case.status = target
        restored_status = target.value
        db.add(case)

    db.commit()

    resumed_run_id: int | None = None
    if payload.auto_resume_agent and remaining_pending == 0 and clar.agent_run_id is not None:
        resumed = resume_agent_run(
            db,
            orig_run_id=clar.agent_run_id,
            user_prompt=payload.comment or (str(effective_note) if effective_note else None),
            trigger_source="CLARIFICATION_RESUME",
            current_user=current_user,
            erp_client=erp_client,
            llm_driver=llm_driver,
            extraction_service=extraction_service,
            embedding_driver=embedding_driver,
        )
        resumed_run_id = resumed.id
        db.refresh(case)

    return ClarificationAnswerResponse(
        clarification_id=clar.id,
        status=clar.status,
        resolved_by=current_user.id,
        restored_status=restored_status,
        case_status=case.status.value,
        resumed_agent_run_id=resumed_run_id,
    )


def _index_supplier_entry(
    entry: Any,
    by_code: dict[str, dict[str, Any]],
    by_id: dict[int, dict[str, Any]],
) -> None:
    if not isinstance(entry, dict) or entry.get("is_active", True) is False:
        return
    raw_id = entry.get("erp_supplier_id")
    if raw_id is None:
        raw_id = entry.get("id")
    if not isinstance(raw_id, int) or isinstance(raw_id, bool) or raw_id <= 0:
        return
    raw_code = entry.get("erp_supplier_code") or entry.get("supplier_code")
    code = str(raw_code).strip() if raw_code else None
    name = str(entry.get("supplier_name") or f"Supplier #{raw_id}").strip()
    email = str(entry.get("contact_email") or "").strip() or None
    normalized = {
        "erp_supplier_id": raw_id,
        "erp_supplier_code": code,
        "supplier_name": name,
        "supplier_email": email,
    }
    by_id.setdefault(raw_id, normalized)
    if code:
        by_code.setdefault(code.upper(), normalized)


@router.post(
    "/{case_id}/supplier-rfqs",
    response_model=SrfqCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_supplier_rfqs(
    case_id: int,
    payload: SrfqCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> SrfqCreateResponse:
    """Create Supplier RFQs (SRFQ-YYYY-NNN), email drafts, and PDFs for PROCUREMENT items."""
    case = _get_case_or_404(db, case_id)

    if case.status not in (
        CaseStatus.RECEIVED,
        CaseStatus.NEEDS_CLARIFICATION,
        CaseStatus.WAITING_SUPPLIER_QUOTES,
    ):
        raise InvalidStateTransitionError(
            f"Cannot create SRFQs while case {case.case_no} is in '{case.status.value}' status.",
            details={"case_id": case.id, "current_status": case.status.value},
        )

    if case.status != CaseStatus.WAITING_SUPPLIER_QUOTES:
        validate_case_transition(
            db,
            case,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            actor_role=current_user.role,
            is_agent=False,
            allow_clarification_to_srfq=True,
        )

    case_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case.id)
            .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
        ).scalars()
    )
    procurement_items = [ci for ci in case_items if ci.fulfillment_source == "PROCUREMENT"]
    if not procurement_items:
        raise ConflictError(
            f"Case {case.case_no} has no PROCUREMENT items requiring supplier RFQs.",
            code="NO_PROCUREMENT_ITEMS",
            details={"case_id": case.id},
        )

    prod_ids = {ci.product_cache_id for ci in procurement_items if ci.product_cache_id is not None}
    products_by_id = {
        p.id: p
        for p in db.execute(select(ProductCache).where(ProductCache.id.in_(prod_ids))).scalars()
    }

    target_suppliers: list[tuple[dict[str, Any], list[RfqCaseItem]]] = []

    if payload.supplier_codes:
        by_code: dict[str, dict[str, Any]] = {}
        by_id: dict[int, dict[str, Any]] = {}
        for prod in db.execute(select(ProductCache)).scalars():
            for entry in list(prod.suppliers_json or []):
                _index_supplier_entry(entry, by_code, by_id)

        requested_codes = [c.strip().upper() for c in payload.supplier_codes if c and c.strip()]
        missing_codes = [c for c in requested_codes if c not in by_code]
        if missing_codes:
            try:
                erp_payload = erp_client.get_suppliers()
                raw_items = erp_payload.get("items") if isinstance(erp_payload, dict) else None
                if isinstance(raw_items, list):
                    for entry in raw_items:
                        _index_supplier_entry(entry, by_code, by_id)
            except AppError as exc:
                logger.warning("Mock ERP supplier lookup unavailable (%s).", exc.code)

        seen_sup_ids: set[int] = set()
        for code in requested_codes:
            sup_info = by_code.get(code)
            if sup_info is None:
                raise ValidationError(
                    f"Supplier code '{code}' was not found in registered ERP suppliers.",
                    code="SUPPLIER_NOT_FOUND",
                    status_code=422,
                    details={"supplier_code": code},
                )
            if sup_info["erp_supplier_id"] not in seen_sup_ids:
                seen_sup_ids.add(sup_info["erp_supplier_id"])
                target_suppliers.append((sup_info, procurement_items))
    else:
        # Auto-discover registered suppliers from products_cache for PROCUREMENT items
        sup_info_by_id: dict[int, dict[str, Any]] = {}
        sup_items_by_id: dict[int, list[RfqCaseItem]] = {}
        for ci in procurement_items:
            prod = products_by_id.get(ci.product_cache_id) if ci.product_cache_id else None
            if prod is None:
                continue
            for entry in list(prod.suppliers_json or []):
                local_by_code: dict[str, dict[str, Any]] = {}
                local_by_id: dict[int, dict[str, Any]] = {}
                _index_supplier_entry(entry, local_by_code, local_by_id)
                for sid, info in local_by_id.items():
                    sup_info_by_id.setdefault(sid, info)
                    sup_items_by_id.setdefault(sid, []).append(ci)

        if not sup_info_by_id:
            raise ValidationError(
                "No registered suppliers found in products_cache for the PROCUREMENT items.",
                code="NO_REGISTERED_SUPPLIERS",
                status_code=422,
                details={"case_id": case.id},
            )
        for sid in sorted(sup_info_by_id.keys()):
            target_suppliers.append((sup_info_by_id[sid], sup_items_by_id[sid]))

    if not target_suppliers:
        raise ValidationError(
            "At least one valid supplier code is required to generate supplier RFQs.",
            code="NO_SUPPLIERS_SELECTED",
            status_code=422,
            details={"case_id": case.id},
        )

    default_due_days = get_setting_int(
        db,
        "supplier_quote_due_days",
        DEFAULT_SUPPLIER_QUOTE_DUE_DAYS,
    )
    due_date = payload.due_date or (date.today() + timedelta(days=default_due_days))

    created_srfqs: list[SupplierRfq] = []
    email_draft_ids: list[int] = []

    for sup_info, sup_items in target_suppliers:
        items_snapshot: list[dict[str, object]] = []
        for ci in sup_items:
            prod = products_by_id.get(ci.product_cache_id) if ci.product_cache_id else None
            items_snapshot.append(
                {
                    "case_item_id": ci.id,
                    "line_no": ci.line_no,
                    "part_number": prod.part_number if prod else (ci.raw_part_number or ""),
                    "product_name": prod.product_name if prod else ci.raw_product_name,
                    "quantity": ci.quantity,
                    "unit": ci.unit,
                }
            )

        srfq = SupplierRfq(
            srfq_no=generate_srfq_no(db),
            case_id=case.id,
            erp_supplier_id=sup_info["erp_supplier_id"],
            erp_supplier_code=sup_info["erp_supplier_code"],
            supplier_name=sup_info["supplier_name"],
            supplier_email=sup_info["supplier_email"],
            status=SupplierRfqStatus.DRAFT.value,
            items_snapshot_json=items_snapshot,
            due_date=due_date,
            created_by=current_user.id,
        )
        db.add(srfq)
        db.flush()

        draft = create_email_draft(
            db,
            case=case,
            draft_type="SUPPLIER_RFQ",
            srfq=srfq,
            created_by_user_id=current_user.id,
            notes=payload.notes,
        )
        email_draft_ids.append(draft.id)

        _, pdf_path = generate_srfq_pdf(srfq=srfq, case=case, persist=True)
        srfq.pdf_storage_path = pdf_path
        db.add(srfq)
        created_srfqs.append(srfq)

    case.status = CaseStatus.WAITING_SUPPLIER_QUOTES
    db.add(case)
    db.commit()

    for srfq in created_srfqs:
        db.refresh(srfq)

    return SrfqCreateResponse(
        case_id=case.id,
        case_status=case.status.value,
        created_srfqs=[_serialize_srfq(s) for s in created_srfqs],
        email_draft_ids=email_draft_ids,
    )


@router.patch("/{case_id}/supplier-rfqs/{srfq_id}", response_model=SrfqUpdateResponse)
def update_supplier_rfq(
    case_id: int,
    srfq_id: int,
    payload: SrfqUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SrfqUpdateResponse:
    """Update SRFQ status (SENT_CONFIRMED / OVERDUE / CANCELLED) or due_date.

    When status == 'OVERDUE', marks SRFQ OVERDUE and auto-creates a SUPPLIER_REMINDER
    email draft WITHOUT modifying rfq_cases.status (per STEP 1 Condition 3).
    """
    case = _get_case_or_404(db, case_id)
    if case.status in _BLOCKED_SRFQ_UPDATE_CASE_STATUSES:
        raise InvalidStateTransitionError(
            f"Cannot update supplier RFQ while case {case.case_no} is in "
            f"'{case.status.value}' status.",
            details={
                "case_id": case.id,
                "srfq_id": srfq_id,
                "current_status": case.status.value,
            },
        )
    srfq = db.execute(
        select(SupplierRfq).where(
            SupplierRfq.id == srfq_id,
            SupplierRfq.case_id == case.id,
        )
    ).scalar_one_or_none()
    if srfq is None:
        raise NotFoundError(
            f"Supplier RFQ {srfq_id} was not found for case {case.case_no}.",
            details={"case_id": case.id, "srfq_id": srfq_id},
        )
    if srfq.status in (SupplierRfqStatus.QUOTED.value, SupplierRfqStatus.CANCELLED.value):
        raise InvalidStateTransitionError(
            f"Supplier RFQ {srfq.srfq_no} with status '{srfq.status}' cannot be modified.",
            details={
                "case_id": case.id,
                "srfq_id": srfq.id,
                "srfq_status": srfq.status,
            },
        )

    if payload.due_date is not None:
        srfq.due_date = payload.due_date

    reminder_email_draft_id: int | None = None
    if payload.status == "SENT_CONFIRMED":
        srfq.status = SupplierRfqStatus.SENT_CONFIRMED.value
        srfq.sent_confirmed_by = current_user.id
        srfq.sent_confirmed_at = datetime.now(UTC)
    elif payload.status == "OVERDUE":
        srfq.status = SupplierRfqStatus.OVERDUE.value
        reminder_draft = create_email_draft(
            db,
            case=case,
            draft_type="SUPPLIER_REMINDER",
            srfq=srfq,
            created_by_user_id=current_user.id,
        )
        reminder_email_draft_id = reminder_draft.id
    elif payload.status == "CANCELLED":
        srfq.status = SupplierRfqStatus.CANCELLED.value

    db.add(srfq)
    db.commit()
    db.refresh(srfq)

    base = _serialize_srfq(srfq)
    return SrfqUpdateResponse(
        **base.model_dump(),
        srfq_id=srfq.id,
        reminder_email_draft_id=reminder_email_draft_id,
    )


@router.get("/{case_id}/supplier-rfqs/{srfq_id}/pdf")
def download_srfq_pdf(
    case_id: int,
    srfq_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Generate and stream the English Supplier Request for Quotation (SRFQ) PDF."""
    case = _get_case_or_404(db, case_id)
    srfq = db.execute(
        select(SupplierRfq).where(
            SupplierRfq.id == srfq_id,
            SupplierRfq.case_id == case.id,
        )
    ).scalar_one_or_none()
    if srfq is None:
        raise NotFoundError(
            f"Supplier RFQ {srfq_id} was not found for case {case.case_no}.",
            details={"case_id": case.id, "srfq_id": srfq_id},
        )

    pdf_bytes, saved_path = generate_srfq_pdf(srfq=srfq, case=case, persist=True)
    if saved_path and srfq.pdf_storage_path != saved_path:
        srfq.pdf_storage_path = saved_path
        db.add(srfq)
        db.commit()

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": pdf_content_disposition(srfq.srfq_no)},
    )


@router.get("/{case_id}/supplier-quotes", response_model=SupplierQuoteListResponse)
def list_case_supplier_quotes(
    case_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SupplierQuoteListResponse:
    """List supplier quotes attached to a case along with origin mismatch flags."""
    case = _get_case_or_404(db, case_id)
    case_items = list(
        db.execute(select(RfqCaseItem).where(RfqCaseItem.case_id == case.id)).scalars()
    )
    case_items_by_id = {ci.id: ci for ci in case_items}
    prod_ids = {ci.product_cache_id for ci in case_items if ci.product_cache_id is not None}
    products_by_id: dict[int, ProductCache] = {}
    trade_meta_by_product_id: dict[int, ProductTradeMeta] = {}
    if prod_ids:
        for prod in db.execute(
            select(ProductCache).where(ProductCache.id.in_(prod_ids))
        ).scalars():
            products_by_id[prod.id] = prod
        for meta in db.execute(
            select(ProductTradeMeta).where(ProductTradeMeta.product_cache_id.in_(prod_ids))
        ).scalars():
            trade_meta_by_product_id[meta.product_cache_id] = meta

    entries = _build_supplier_quotes_entries(
        db,
        case_id=case.id,
        case_items_by_id=case_items_by_id,
        products_by_id=products_by_id,
        trade_meta_by_product_id=trade_meta_by_product_id,
    )
    return SupplierQuoteListResponse(case_id=case.id, items=entries, total=len(entries))


@router.post("/{case_id}/supplier-quotes/compare", response_model=SupplierQuoteCompareResponse)
def compare_case_supplier_quotes(
    case_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SupplierQuoteCompareResponse:
    """Deterministically rank supplier quotes by completeness, total cost, and lead time."""
    result = compare_supplier_quotes(db, case_id)
    return SupplierQuoteCompareResponse.model_validate(result)


@router.post("/{case_id}/supplier-quotes/select", response_model=SupplierQuoteSelectResponse)
def select_case_supplier_quote(
    case_id: int,
    payload: SupplierQuoteSelectRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SupplierQuoteSelectResponse:
    """Human-only confirmation of supplier selection (SINGLE or SPLIT)."""
    selections = (
        [sel.model_dump() for sel in payload.item_selections]
        if payload.item_selections is not None
        else None
    )
    result = select_supplier_quote(
        db,
        case_id=case_id,
        selection_mode=payload.selection_mode,
        supplier_quote_id=payload.supplier_quote_id,
        item_selections=selections,
        selection_reason=payload.selection_reason,
        current_user=current_user,
    )
    return SupplierQuoteSelectResponse.model_validate(result)


@router.post("/{case_id}/confirm-order", response_model=ConfirmOrderResponse)
def confirm_case_order(
    case_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ConfirmOrderResponse:
    """Human-only order confirmation transitioning APPROVED -> ORDERED with ERP stock reserve."""
    case_stmt = select(RfqCase).where(RfqCase.id == case_id)
    if is_postgresql(db):
        case_stmt = case_stmt.with_for_update()
    case = db.execute(case_stmt).scalar_one_or_none()
    if case is None:
        raise NotFoundError(f"RFQ case {case_id} was not found.", details={"case_id": case_id})
    validate_case_transition(
        db,
        case,
        CaseStatus.ORDERED,
        actor_role=current_user.role,
        is_agent=False,
    )

    approved_quo = db.execute(
        select(Quotation)
        .where(
            Quotation.case_id == case.id,
            Quotation.status == QuotationStatus.APPROVED.value,
        )
        .limit(1)
    ).scalar_one_or_none()
    if approved_quo is None:
        raise ConflictError(
            f"Case {case.case_no} does not have an APPROVED quotation.",
            code="NO_APPROVED_QUOTATION",
            details={"case_id": case.id},
        )

    # Reserve INVENTORY-fulfilled items in Mock ERP before finalizing ORDERED status.
    inventory_rows = db.execute(
        select(RfqCaseItem, ProductCache)
        .join(ProductCache, ProductCache.id == RfqCaseItem.product_cache_id)
        .where(
            RfqCaseItem.case_id == case.id,
            RfqCaseItem.fulfillment_source == "INVENTORY",
        )
        .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
    ).all()

    if inventory_rows:
        qty_by_part: dict[str, int] = {}
        for case_item, product in inventory_rows:
            qty_by_part[product.part_number] = (
                qty_by_part.get(product.part_number, 0) + int(case_item.quantity)
            )
        reserve_items = [
            {"part_number": pn, "quantity": qty}
            for pn, qty in sorted(qty_by_part.items())
        ]
        reservation_uuid = uuid.uuid5(
            uuid.NAMESPACE_URL, f"tradeflow:inventory-reserve:{case.case_no}"
        )
        reservation_key = str(reservation_uuid)
        req_payload: dict[str, object] = {
            "action": "RESERVE",
            "case_no": case.case_no,
            "items": reserve_items,
        }
        started = time.perf_counter()
        try:
            reserve_resp = erp_client.reserve_inventory(
                reserve_items,
                idempotency_key=reservation_key,
            )
            duration_ms = int((time.perf_counter() - started) * 1000)
            db.add(
                ErpSyncLog(
                    sync_type="INVENTORY_CHECK",
                    direction="PUSH",
                    entity_type="RFQ_CASE",
                    entity_id=case.id,
                    idempotency_key=reservation_uuid,
                    request_payload=req_payload,
                    response_payload=reserve_resp,
                    http_status=200,
                    status="SUCCESS",
                    retry_count=0,
                    error_message=None,
                    duration_ms=duration_ms,
                    triggered_by=current_user.id,
                )
            )
        except (ErpUpstreamError, AppError, httpx.HTTPError) as exc:
            duration_ms = (
                exc.duration_ms
                if isinstance(exc, ErpUpstreamError) and exc.duration_ms is not None
                else int((time.perf_counter() - started) * 1000)
            )
            if isinstance(exc, ErpUpstreamError):
                http_status: int | None = exc.http_status
                upstream_code: str | None = exc.upstream_code
                resp_payload = (
                    exc.upstream_body if isinstance(exc.upstream_body, dict) else None
                )
                err_message = exc.message
            elif isinstance(exc, AppError):
                http_status = None
                upstream_code = exc.code
                resp_payload = None
                err_message = exc.message
            else:
                http_status = 504 if isinstance(exc, httpx.TimeoutException) else 503
                upstream_code = "ERP_UNAVAILABLE"
                resp_payload = None
                err_message = str(exc) or type(exc).__name__

            db.add(
                ErpSyncLog(
                    sync_type="INVENTORY_CHECK",
                    direction="PUSH",
                    entity_type="RFQ_CASE",
                    entity_id=case.id,
                    idempotency_key=reservation_uuid,
                    request_payload=req_payload,
                    response_payload=resp_payload,
                    http_status=http_status,
                    status="FAILED",
                    retry_count=0,
                    error_message=err_message,
                    duration_ms=duration_ms,
                    triggered_by=current_user.id,
                )
            )
            db.commit()
            if http_status == 409 and upstream_code == "INSUFFICIENT_INVENTORY":
                raw_details = (
                    resp_payload.get("details", {}) if isinstance(resp_payload, dict) else {}
                )
                conflict_details = dict(raw_details) if isinstance(raw_details, dict) else {}
                conflict_details["recovery_guidance"] = (
                    "ERP 가용 재고가 부족합니다. 재고 재판정(check-inventory)을 다시 실행해 "
                    "부족 품목을 외부 조달(PROCUREMENT)로 전환하거나 수량을 조정해 주세요."
                )
                raise ConflictError(
                    err_message,
                    code="INSUFFICIENT_INVENTORY",
                    details=conflict_details,
                ) from exc
            logger.warning(
                "ERP inventory reservation failed for case %s; keeping APPROVED status: %s",
                case.case_no,
                err_message,
            )
            raise ServiceUnavailableError(
                "Mock ERP is unavailable; cannot confirm order without reserving inventory.",
                code="ERP_UNAVAILABLE",
                details={"case_id": case.id},
            ) from exc

    now_utc = datetime.now(UTC)
    case.status = CaseStatus.ORDERED
    case.ordered_by = current_user.id
    case.ordered_at = now_utc
    db.add(case)
    db.commit()
    db.refresh(case)

    procurement_count = int(
        db.execute(
            select(func.count(RfqCaseItem.id)).where(
                RfqCaseItem.case_id == case.id,
                RfqCaseItem.fulfillment_source == "PROCUREMENT",
            )
        ).scalar_one()
    )

    return ConfirmOrderResponse(
        case_id=case.id,
        case_no=case.case_no,
        status=case.status.value,
        ordered_by=current_user.id,
        ordered_at=case.ordered_at or now_utc,
        has_procurement_items=procurement_count > 0,
    )


@router.post("/{case_id}/cancel", response_model=CancelCaseResponse)
def cancel_case(
    case_id: int,
    payload: CancelCaseRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> CancelCaseResponse:
    """Human-only case cancellation (ORDERED + ERP_SYNCED PO requires MANAGER role)."""
    case_stmt = select(RfqCase).where(RfqCase.id == case_id)
    if is_postgresql(db):
        case_stmt = case_stmt.with_for_update()
    case = db.execute(case_stmt).scalar_one_or_none()
    if case is None:
        raise NotFoundError(f"RFQ case {case_id} was not found.", details={"case_id": case_id})

    validate_case_transition(
        db,
        case,
        CaseStatus.CANCELLED,
        actor_role=current_user.role,
        is_agent=False,
    )

    previous_status = case.status
    if previous_status == CaseStatus.ORDERED:
        inventory_rows = db.execute(
            select(RfqCaseItem, ProductCache)
            .join(ProductCache, ProductCache.id == RfqCaseItem.product_cache_id)
            .where(
                RfqCaseItem.case_id == case.id,
                RfqCaseItem.fulfillment_source == "INVENTORY",
            )
            .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
        ).all()
        if inventory_rows:
            qty_by_part: dict[str, int] = {}
            for case_item, product in inventory_rows:
                qty_by_part[product.part_number] = (
                    qty_by_part.get(product.part_number, 0) + int(case_item.quantity)
                )
            release_items = [
                {"part_number": pn, "quantity": qty}
                for pn, qty in sorted(qty_by_part.items())
            ]
            reservation_uuid = uuid.uuid5(
                uuid.NAMESPACE_URL, f"tradeflow:inventory-reserve:{case.case_no}"
            )
            reservation_key = str(reservation_uuid)
            req_payload: dict[str, object] = {
                "action": "RELEASE",
                "case_no": case.case_no,
                "items": release_items,
            }
            started = time.perf_counter()
            try:
                release_resp = erp_client.release_inventory(
                    release_items,
                    idempotency_key=reservation_key,
                )
                duration_ms = int((time.perf_counter() - started) * 1000)
                db.add(
                    ErpSyncLog(
                        sync_type="INVENTORY_CHECK",
                        direction="PUSH",
                        entity_type="RFQ_CASE",
                        entity_id=case.id,
                        idempotency_key=reservation_uuid,
                        request_payload=req_payload,
                        response_payload=release_resp,
                        http_status=200,
                        status="SUCCESS",
                        retry_count=0,
                        error_message=None,
                        duration_ms=duration_ms,
                        triggered_by=current_user.id,
                    )
                )
            except (ErpUpstreamError, AppError, httpx.HTTPError) as exc:
                duration_ms = (
                    exc.duration_ms
                    if isinstance(exc, ErpUpstreamError) and exc.duration_ms is not None
                    else int((time.perf_counter() - started) * 1000)
                )
                if isinstance(exc, ErpUpstreamError):
                    http_status: int | None = exc.http_status
                    resp_payload = (
                        exc.upstream_body if isinstance(exc.upstream_body, dict) else None
                    )
                    err_message = exc.message
                elif isinstance(exc, AppError):
                    http_status = None
                    resp_payload = None
                    err_message = exc.message
                else:
                    http_status = 504 if isinstance(exc, httpx.TimeoutException) else 503
                    resp_payload = None
                    err_message = str(exc) or type(exc).__name__
                db.add(
                    ErpSyncLog(
                        sync_type="INVENTORY_CHECK",
                        direction="PUSH",
                        entity_type="RFQ_CASE",
                        entity_id=case.id,
                        idempotency_key=reservation_uuid,
                        request_payload=req_payload,
                        response_payload=resp_payload,
                        http_status=http_status,
                        status="FAILED",
                        retry_count=0,
                        error_message=err_message,
                        duration_ms=duration_ms,
                        triggered_by=current_user.id,
                    )
                )
                logger.warning(
                    "ERP inventory release unavailable for cancelled case %s: %s",
                    case.case_no,
                    err_message,
                )

    now_utc = datetime.now(UTC)
    case.previous_status = previous_status
    case.status = CaseStatus.CANCELLED
    case.cancel_reason = payload.cancel_reason
    case.cancelled_by = current_user.id
    case.cancelled_at = now_utc
    db.add(case)
    db.commit()
    db.refresh(case)

    return CancelCaseResponse(
        case_id=case.id,
        case_no=case.case_no,
        status=case.status.value,
        cancel_reason=case.cancel_reason or payload.cancel_reason,
        cancelled_by=current_user.id,
        cancelled_at=case.cancelled_at or now_utc,
    )


@router.get("/{case_id}/email-drafts", response_model=EmailDraftListResponse)
def list_case_email_drafts(
    case_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EmailDraftListResponse:
    """List English email drafts associated with a case."""
    case = _get_case_or_404(db, case_id)
    stmt = select(EmailDraft).where(EmailDraft.case_id == case.id)
    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    rows = list(
        db.execute(
            stmt.order_by(EmailDraft.created_at.desc(), EmailDraft.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return EmailDraftListResponse(
        items=[EmailDraftResponse.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post(
    "/{case_id}/email-drafts",
    response_model=EmailDraftResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_case_email_draft(
    case_id: int,
    payload: EmailDraftCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EmailDraftResponse:
    """Create a situational English email draft (review only; external sending excluded)."""
    case = _get_case_or_404(db, case_id)

    srfq: SupplierRfq | None = None
    if payload.srfq_id is not None:
        srfq = db.execute(
            select(SupplierRfq).where(
                SupplierRfq.id == payload.srfq_id,
                SupplierRfq.case_id == case.id,
            )
        ).scalar_one_or_none()
        if srfq is None:
            raise NotFoundError(
                f"Supplier RFQ {payload.srfq_id} was not found for case {case.case_no}.",
                details={"case_id": case.id, "srfq_id": payload.srfq_id},
            )

    quotation: Quotation | None = None
    if payload.quotation_id is not None:
        quotation = db.execute(
            select(Quotation).where(
                Quotation.id == payload.quotation_id,
                Quotation.case_id == case.id,
            )
        ).scalar_one_or_none()
        if quotation is None:
            raise NotFoundError(
                f"Quotation {payload.quotation_id} was not found for case {case.case_no}.",
                details={"case_id": case.id, "quotation_id": payload.quotation_id},
            )

    draft = create_email_draft(
        db,
        case=case,
        draft_type=payload.draft_type,
        srfq=srfq,
        quotation=quotation,
        recipient_name=payload.recipient_name,
        recipient_email=payload.recipient_email,
        created_by_user_id=current_user.id,
    )
    db.commit()
    db.refresh(draft)
    return EmailDraftResponse.model_validate(draft)
