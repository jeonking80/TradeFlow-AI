"""Commercial invoice issuance, listing, detail, and PDF download router."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.security import get_current_user
from app.core.state_machine import validate_case_transition
from app.db import get_db
from app.models.cases import RfqCase, RfqCaseItem
from app.models.enums import CaseStatus, InvoiceStatus, PurchaseOrderStatus, QuotationStatus
from app.models.master import Customer, User
from app.models.trade_docs import (
    CommercialInvoice,
    PurchaseOrder,
    PurchaseOrderItem,
    Quotation,
    QuotationItem,
)
from app.schemas.invoices import (
    InvoiceCreateRequest,
    InvoiceItemResponse,
    InvoiceListResponse,
    InvoiceResponse,
)
from app.services.pdf_service import generate_invoice_pdf, pdf_content_disposition
from app.services.pricing_service import format_money, generate_invoice_no

router = APIRouter(prefix="/invoices", tags=["invoices"])


def serialize_invoice(
    invoice: CommercialInvoice,
    *,
    quotation_no: str,
    case_status: str,
) -> InvoiceResponse:
    """Convert a CommercialInvoice ORM row into the canonical InvoiceResponse DTO."""
    items_dto: list[InvoiceItemResponse] = []
    for idx, raw in enumerate(list(invoice.items_snapshot_json or []), start=1):
        if not isinstance(raw, dict):
            continue
        raw_case_item_id = raw.get("case_item_id")
        items_dto.append(
            InvoiceItemResponse(
                line_no=int(raw.get("line_no", idx)),
                case_item_id=int(raw_case_item_id) if isinstance(raw_case_item_id, int) else None,
                part_number=str(raw.get("part_number") or ""),
                product_name=str(raw.get("product_name") or ""),
                hs_code=str(raw.get("hs_code") or ""),
                origin_country=str(raw.get("origin_country") or ""),
                quantity=int(raw.get("quantity", 0)),
                unit=str(raw.get("unit") or "EA"),
                unit_sell_price=format_money(str(raw.get("unit_sell_price") or "0.00")),
                line_total=format_money(str(raw.get("line_total") or "0.00")),
            )
        )

    subtotal_str = format_money(invoice.subtotal_amount)
    surcharge_str = format_money(invoice.surcharge_amount)
    total_str = format_money(invoice.total_amount)
    return InvoiceResponse(
        id=invoice.id,
        invoice_id=invoice.id,
        invoice_no=invoice.invoice_no,
        case_id=invoice.case_id,
        quotation_id=invoice.quotation_id,
        quotation_no=quotation_no,
        currency=invoice.currency.strip(),
        incoterms=invoice.incoterms,
        port_of_loading=invoice.port_of_loading,
        port_of_discharge=invoice.port_of_discharge,
        shipment_date=invoice.shipment_date,
        vessel_or_flight=invoice.vessel_or_flight,
        payment_terms=invoice.payment_terms,
        subtotal_amount=subtotal_str,
        surcharge_amount=surcharge_str,
        total_amount=total_str,
        total_sell=subtotal_str,
        grand_total=total_str,
        status=invoice.status,
        case_status=case_status,
        issued_at=invoice.issued_at or invoice.created_at,
        created_at=invoice.created_at,
        items=items_dto,
    )


@router.get("", response_model=InvoiceListResponse)
def list_invoices(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    case_id: int | None = Query(default=None, ge=1),
    status_filter: str | None = Query(default=None, alias="status"),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InvoiceListResponse:
    """List commercial invoices with pagination and optional filters."""
    stmt = select(CommercialInvoice)
    if case_id is not None:
        stmt = stmt.where(CommercialInvoice.case_id == case_id)
    if status_filter is not None:
        stmt = stmt.where(CommercialInvoice.status == status_filter)

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    rows = list(
        db.execute(
            stmt.order_by(CommercialInvoice.issued_at.desc(), CommercialInvoice.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )

    quo_ids = {inv.quotation_id for inv in rows}
    case_ids = {inv.case_id for inv in rows}
    quo_no_map: dict[int, str] = {}
    if quo_ids:
        for qid, qno in db.execute(
            select(Quotation.id, Quotation.quotation_no).where(Quotation.id.in_(quo_ids))
        ).all():
            quo_no_map[int(qid)] = str(qno)
    case_status_map: dict[int, str] = {}
    if case_ids:
        for cid, cstatus in db.execute(
            select(RfqCase.id, RfqCase.status).where(RfqCase.id.in_(case_ids))
        ).all():
            case_status_map[int(cid)] = (
                cstatus.value if isinstance(cstatus, CaseStatus) else str(cstatus)
            )

    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return InvoiceListResponse(
        items=[
            serialize_invoice(
                inv,
                quotation_no=quo_no_map.get(inv.quotation_id, ""),
                case_status=case_status_map.get(inv.case_id, CaseStatus.INVOICED.value),
            )
            for inv in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=InvoiceResponse, status_code=status.HTTP_201_CREATED)
def create_invoice(
    payload: InvoiceCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InvoiceResponse:
    """Issue a Commercial Invoice from an ORDERED case and close the deal (ORDERED -> INVOICED)."""
    case = db.execute(select(RfqCase).where(RfqCase.id == payload.case_id)).scalar_one_or_none()
    if case is None:
        raise NotFoundError(
            f"RFQ case {payload.case_id} was not found.",
            details={"case_id": payload.case_id},
        )

    validate_case_transition(
        db,
        case,
        CaseStatus.INVOICED,
        actor_role=current_user.role,
        is_agent=False,
    )

    existing_invoice = db.execute(
        select(CommercialInvoice).where(
            CommercialInvoice.case_id == case.id,
            CommercialInvoice.status != InvoiceStatus.VOID.value,
        )
    ).scalar_one_or_none()
    if existing_invoice is not None:
        raise ConflictError(
            f"An active commercial invoice ({existing_invoice.invoice_no}) already exists "
            f"for case {case.case_no}.",
            code="DUPLICATE_INVOICE",
            details={
                "case_id": case.id,
                "existing_invoice_id": existing_invoice.id,
                "existing_invoice_no": existing_invoice.invoice_no,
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
            f"Case {case.case_no} requires an APPROVED quotation before issuing an invoice.",
            code="NO_APPROVED_QUOTATION",
            details={"case_id": case.id},
        )

    if case.customer_id is None:
        raise ConflictError(
            f"Case {case.case_no} must be linked to an ACTIVE customer before issuing an invoice.",
            code="CUSTOMER_NOT_ACTIVE",
            details={"case_id": case.id, "customer_id": None},
        )
    customer = db.execute(
        select(Customer).where(Customer.id == case.customer_id)
    ).scalar_one_or_none()
    if customer is None:
        raise NotFoundError(
            f"Customer {case.customer_id} was not found.",
            details={"customer_id": case.customer_id},
        )
    if customer.status != "ACTIVE":
        raise ConflictError(
            f"Customer '{customer.company_name}' must be ACTIVE before issuing an invoice.",
            code="CUSTOMER_NOT_ACTIVE",
            details={"customer_id": customer.id, "customer_status": customer.status},
        )

    # T12 guard: all PROCUREMENT items (if any) must have non-cancelled PO coverage
    procurement_item_ids = {
        int(ci_id)
        for ci_id in db.execute(
            select(RfqCaseItem.id).where(
                RfqCaseItem.case_id == case.id,
                RfqCaseItem.fulfillment_source == "PROCUREMENT",
            )
        ).scalars()
    }
    if procurement_item_ids:
        covered_item_ids = {
            int(ci_id)
            for ci_id in db.execute(
                select(PurchaseOrderItem.case_item_id)
                .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
                .where(
                    PurchaseOrder.case_id == case.id,
                    PurchaseOrder.status != PurchaseOrderStatus.CANCELLED.value,
                )
            ).scalars()
        }
        uncovered = sorted(procurement_item_ids - covered_item_ids)
        if uncovered:
            raise ConflictError(
                "All PROCUREMENT items must have active Purchase Orders before issuing a "
                "Commercial Invoice.",
                code="PURCHASE_ORDER_REQUIRED",
                details={"case_id": case.id, "uncovered_case_item_ids": uncovered},
            )

    q_items = list(
        db.execute(
            select(QuotationItem)
            .where(QuotationItem.quotation_id == approved_quotation.id)
            .order_by(QuotationItem.line_no.asc(), QuotationItem.id.asc())
        ).scalars()
    )
    if not q_items:
        raise ValidationError(
            f"Approved quotation {approved_quotation.quotation_no} contains no items.",
            code="MISSING_TRADE_FIELDS",
            status_code=422,
            details={"quotation_id": approved_quotation.id},
        )

    port_of_discharge = (
        approved_quotation.port_of_discharge or case.port_of_discharge or ""
    ).strip()
    if not port_of_discharge:
        raise ValidationError(
            "port_of_discharge is required before issuing a Commercial Invoice.",
            code="MISSING_TRADE_FIELDS",
            status_code=422,
            details={"missing_field": "port_of_discharge"},
        )

    incoterms = (approved_quotation.incoterms or case.incoterms or "").strip()
    port_of_loading = (approved_quotation.port_of_loading or case.port_of_loading or "").strip()
    payment_terms = (
        payload.payment_terms or approved_quotation.payment_terms or customer.default_payment_terms
    ).strip()
    if not incoterms or not port_of_loading or not payment_terms:
        raise ValidationError(
            "incoterms, port_of_loading, and payment_terms are required for a Commercial Invoice.",
            code="MISSING_TRADE_FIELDS",
            status_code=422,
        )

    items_snapshot: list[dict[str, object]] = []
    for qi in q_items:
        if not (qi.hs_code or "").strip() or not (qi.origin_country or "").strip():
            raise ValidationError(
                f"Item '{qi.part_number}' is missing required hs_code or origin_country.",
                code="MISSING_TRADE_FIELDS",
                status_code=422,
                details={"part_number": qi.part_number, "quotation_item_id": qi.id},
            )
        items_snapshot.append(
            {
                "line_no": qi.line_no,
                "case_item_id": qi.case_item_id,
                "part_number": qi.part_number,
                "product_name": qi.product_name,
                "hs_code": qi.hs_code.strip(),
                "origin_country": qi.origin_country.strip(),
                "quantity": qi.quantity,
                "unit": qi.unit,
                "unit_sell_price": format_money(qi.unit_sell_price),
                "line_total": format_money(qi.line_sell),
            }
        )

    invoice = CommercialInvoice(
        invoice_no=generate_invoice_no(db),
        case_id=case.id,
        quotation_id=approved_quotation.id,
        customer_id=customer.id,
        currency="USD",
        incoterms=incoterms,
        port_of_loading=port_of_loading,
        port_of_discharge=port_of_discharge,
        shipment_date=payload.shipment_date,
        vessel_or_flight=(payload.vessel_or_flight.strip() if payload.vessel_or_flight else None),
        payment_terms=payment_terms,
        subtotal_amount=approved_quotation.total_sell,
        surcharge_amount=approved_quotation.surcharge_amount,
        total_amount=approved_quotation.grand_total,
        items_snapshot_json=items_snapshot,
        status=InvoiceStatus.ISSUED.value,
        issued_by=current_user.id,
    )
    db.add(invoice)
    db.flush()

    case.status = CaseStatus.INVOICED
    db.add(case)
    db.flush()

    _, pdf_path = generate_invoice_pdf(
        invoice=invoice,
        case=case,
        quotation_no=approved_quotation.quotation_no,
        customer=customer,
        persist=True,
    )
    invoice.pdf_storage_path = pdf_path
    db.add(invoice)

    db.commit()
    db.refresh(invoice)

    return serialize_invoice(
        invoice,
        quotation_no=approved_quotation.quotation_no,
        case_status=case.status.value,
    )


@router.get("/{invoice_id}", response_model=InvoiceResponse)
def get_invoice(
    invoice_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InvoiceResponse:
    """Fetch commercial invoice details."""
    invoice = db.execute(
        select(CommercialInvoice).where(CommercialInvoice.id == invoice_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise NotFoundError(
            f"Commercial invoice {invoice_id} was not found.",
            details={"invoice_id": invoice_id},
        )
    quotation = db.execute(
        select(Quotation).where(Quotation.id == invoice.quotation_id)
    ).scalar_one()
    case = db.execute(select(RfqCase).where(RfqCase.id == invoice.case_id)).scalar_one()
    return serialize_invoice(
        invoice,
        quotation_no=quotation.quotation_no,
        case_status=case.status.value,
    )


@router.get("/{invoice_id}/pdf")
def download_invoice_pdf(
    invoice_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Generate and stream the English Commercial Invoice PDF."""
    invoice = db.execute(
        select(CommercialInvoice).where(CommercialInvoice.id == invoice_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise NotFoundError(
            f"Commercial invoice {invoice_id} was not found.",
            details={"invoice_id": invoice_id},
        )
    quotation = db.execute(
        select(Quotation).where(Quotation.id == invoice.quotation_id)
    ).scalar_one()
    case = db.execute(select(RfqCase).where(RfqCase.id == invoice.case_id)).scalar_one()
    customer = db.execute(
        select(Customer).where(Customer.id == invoice.customer_id)
    ).scalar_one_or_none()

    pdf_bytes, saved_path = generate_invoice_pdf(
        invoice=invoice,
        case=case,
        quotation_no=quotation.quotation_no,
        customer=customer,
        persist=True,
    )
    if saved_path and invoice.pdf_storage_path != saved_path:
        invoice.pdf_storage_path = saved_path
        db.add(invoice)
        db.commit()

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": pdf_content_disposition(invoice.invoice_no)},
    )
