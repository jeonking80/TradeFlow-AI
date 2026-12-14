"""Customer quotation management, immutable versioning, approval, rejection, and PDF router."""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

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
from app.core.state_machine import validate_case_transition
from app.db import get_db
from app.models.cases import RfqCase
from app.models.enums import CaseStatus, QuotationStatus
from app.models.master import Customer, User
from app.models.trade_docs import Quotation, QuotationItem
from app.schemas.quotations import (
    QuotationApproveRequest,
    QuotationApproveResponse,
    QuotationCreateRequest,
    QuotationItemResponse,
    QuotationListResponse,
    QuotationPatchRequest,
    QuotationRejectRequest,
    QuotationRejectResponse,
    QuotationResponse,
)
from app.services.email_draft_service import create_email_draft
from app.services.extraction_service import is_non_fob_incoterms
from app.services.pdf_service import generate_quotation_pdf, pdf_content_disposition
from app.services.pricing_service import (
    DEFAULT_QUOTATION_VALIDITY_DAYS,
    CasePriceCalculation,
    calculate_case_pricing,
    format_money,
    generate_quotation_no,
    get_setting_int,
    q2,
)

router = APIRouter(prefix="/quotations", tags=["quotations"])

_LEAD_DAYS_RE = re.compile(r"(\d+)\s*days?", re.IGNORECASE)


def _extract_lead_time_days(delivery_terms: str | None) -> int | None:
    if not delivery_terms:
        return None
    match = _LEAD_DAYS_RE.search(delivery_terms)
    if match:
        val = int(match.group(1))
        return val if val > 0 else None
    return None


def serialize_quotation(
    quotation: Quotation,
    items: list[QuotationItem],
) -> QuotationResponse:
    """Convert a Quotation ORM row + items into the canonical QuotationResponse DTO."""
    base_date = (quotation.created_at or datetime.now(UTC)).date()
    validity_days = max(1, (quotation.valid_until - base_date).days)
    ordered_items = sorted(items, key=lambda row: (row.line_no, row.id))
    return QuotationResponse(
        id=quotation.id,
        quotation_id=quotation.id,
        quotation_no=quotation.quotation_no,
        case_id=quotation.case_id,
        version=quotation.version,
        status=quotation.status,
        currency=quotation.currency.strip(),
        incoterms=quotation.incoterms,
        port_of_loading=quotation.port_of_loading,
        port_of_discharge=quotation.port_of_discharge,
        requires_manual_surcharge=bool(quotation.requires_manual_surcharge),
        surcharge_amount=format_money(quotation.surcharge_amount),
        surcharge_note=quotation.surcharge_note,
        surcharge_confirmed=bool(quotation.surcharge_confirmed),
        delivery_lead_time_days=_extract_lead_time_days(quotation.delivery_terms),
        delivery_lead_time_text=quotation.delivery_terms,
        payment_terms=quotation.payment_terms,
        validity_days=validity_days,
        valid_until=quotation.valid_until,
        applied_markup_rate=format_money(quotation.applied_markup_rate),
        total_cost=format_money(quotation.total_cost),
        total_sell=format_money(quotation.total_sell),
        grand_total=format_money(quotation.grand_total),
        gross_profit=format_money(quotation.gross_profit),
        gross_margin_rate=format_money(quotation.gross_margin_rate),
        min_gross_margin_rate=format_money(quotation.min_gross_margin_threshold),
        is_below_min_margin=bool(quotation.is_below_min_margin),
        required_approver_role="MANAGER" if quotation.is_below_min_margin else "STAFF",
        approved_by=quotation.approved_by,
        approved_at=quotation.approved_at,
        approval_comment=quotation.approval_comment,
        created_at=quotation.created_at,
        items=[
            QuotationItemResponse(
                id=qi.id,
                case_item_id=qi.case_item_id,
                line_no=qi.line_no,
                part_number=qi.part_number,
                product_name=qi.product_name,
                hs_code=qi.hs_code,
                origin_country=qi.origin_country,
                fulfillment_source=qi.fulfillment_source,
                quantity=qi.quantity,
                unit=qi.unit or "EA",
                unit_cost=format_money(qi.unit_cost),
                unit_sell_price=format_money(qi.unit_sell_price),
                line_total=format_money(qi.line_sell),
            )
            for qi in ordered_items
        ],
    )


def _load_quotation_items_map(
    db: Session,
    quotation_ids: list[int],
) -> dict[int, list[QuotationItem]]:
    if not quotation_ids:
        return {}
    rows = list(
        db.execute(
            select(QuotationItem)
            .where(QuotationItem.quotation_id.in_(quotation_ids))
            .order_by(QuotationItem.quotation_id.asc(), QuotationItem.line_no.asc())
        ).scalars()
    )
    grouped: dict[int, list[QuotationItem]] = {qid: [] for qid in quotation_ids}
    for row in rows:
        grouped.setdefault(row.quotation_id, []).append(row)
    return grouped


def _resolve_active_customer(db: Session, case: RfqCase) -> Customer:
    if case.customer_id is None:
        raise ConflictError(
            f"Case {case.case_no} must be linked to an ACTIVE customer before creating a "
            "quotation.",
            code="CUSTOMER_NOT_ACTIVE",
            details={"case_id": case.id, "customer_id": None},
        )
    customer = db.execute(
        select(Customer).where(Customer.id == case.customer_id)
    ).scalar_one_or_none()
    if customer is None:
        raise NotFoundError(
            f"Linked customer {case.customer_id} was not found.",
            details={"customer_id": case.customer_id},
        )
    if customer.status != "ACTIVE":
        raise ConflictError(
            f"Customer '{customer.company_name}' must be ACTIVE before creating a quotation.",
            code="CUSTOMER_NOT_ACTIVE",
            details={"customer_id": customer.id, "customer_status": customer.status},
        )
    return customer


def _build_versioned_quotation_no(base_quotation_no: str, version: int) -> str:
    root_no = re.sub(r"-v\d+$", "", base_quotation_no.strip())
    if version <= 1:
        return root_no
    return f"{root_no}-v{version}"[:32]


def _resolve_surcharge_terms(
    *,
    incoterms: str,
    payload_surcharge_amount: Decimal | None,
    payload_surcharge_note: str | None,
    payload_surcharge_confirmed: bool | None,
    base_requires_manual_surcharge: bool,
    base_surcharge_amount: Decimal,
    base_surcharge_note: str | None,
    base_surcharge_confirmed: bool,
) -> tuple[bool, Decimal, str | None, bool]:
    """Resolve (requires_manual_surcharge, surcharge_amount, surcharge_note, surcharge_confirmed).

    For FOB quotations (requires_manual_surcharge == False):
    - Rejects any explicit non-zero surcharge_amount with 422 SURCHARGE_NOT_ALLOWED_FOR_FOB.
    - Resets surcharge_amount=0.00, surcharge_note=None, surcharge_confirmed=False so reverting
      from CIF/non-FOB back to FOB never carries stale surcharge figures or notes.
    """
    requires_manual_surcharge = is_non_fob_incoterms(incoterms)
    if not requires_manual_surcharge:
        if payload_surcharge_amount is not None and q2(payload_surcharge_amount) > Decimal("0.00"):
            raise ValidationError(
                f"FOB quotations ('{incoterms}') cannot carry a non-zero surcharge amount.",
                code="SURCHARGE_NOT_ALLOWED_FOR_FOB",
                status_code=422,
                details={
                    "incoterms": incoterms,
                    "surcharge_amount": format_money(payload_surcharge_amount),
                },
            )
        return False, Decimal("0.00"), None, False

    surcharge_amount = (
        q2(payload_surcharge_amount)
        if payload_surcharge_amount is not None
        else q2(base_surcharge_amount)
    )
    surcharge_note = (
        payload_surcharge_note if payload_surcharge_note is not None else base_surcharge_note
    )
    if payload_surcharge_confirmed is not None:
        surcharge_confirmed = bool(payload_surcharge_confirmed)
    elif not base_requires_manual_surcharge:
        # Switching from FOB to non-FOB requires explicit surcharge confirmation
        surcharge_confirmed = False
    else:
        surcharge_confirmed = bool(base_surcharge_confirmed)
    return True, surcharge_amount, surcharge_note, surcharge_confirmed


def _quotation_matches_effective(
    *,
    existing: Quotation,
    existing_items: list[QuotationItem],
    incoterms: str,
    port_of_loading: str,
    port_of_discharge: str | None,
    requires_manual_surcharge: bool,
    surcharge_note: str | None,
    surcharge_confirmed: bool,
    payment_terms: str,
    valid_until: date,
    pricing: CasePriceCalculation,
) -> bool:
    """Return True if an active quotation already matches all target terms and computed pricing."""
    if (
        existing.incoterms != incoterms
        or existing.port_of_loading != port_of_loading
        or existing.port_of_discharge != port_of_discharge
        or bool(existing.requires_manual_surcharge) != requires_manual_surcharge
        or q2(existing.surcharge_amount) != pricing.surcharge_amount
        or existing.surcharge_note != surcharge_note
        or bool(existing.surcharge_confirmed) != surcharge_confirmed
        or q2(existing.applied_markup_rate) != pricing.applied_markup_rate
        or existing.payment_terms != payment_terms
        or existing.valid_until != valid_until
        or (existing.delivery_terms or "") != (pricing.delivery_lead_time_text or "")
        or q2(existing.total_cost) != pricing.total_cost
        or q2(existing.total_sell) != pricing.total_sell
        or q2(existing.grand_total) != pricing.grand_total
        or q2(existing.gross_profit) != pricing.gross_profit
        or q2(existing.gross_margin_rate) != pricing.gross_margin_rate
        or q2(existing.min_gross_margin_threshold) != pricing.min_gross_margin_rate
        or bool(existing.is_below_min_margin) != pricing.is_below_min_margin
    ):
        return False

    ordered_existing = sorted(existing_items, key=lambda row: (row.line_no, row.id))
    if len(ordered_existing) != len(pricing.items):
        return False

    for old_item, new_line in zip(ordered_existing, pricing.items, strict=True):
        if (
            old_item.case_item_id != new_line.case_item_id
            or old_item.line_no != new_line.line_no
            or old_item.part_number != new_line.part_number
            or old_item.product_name != new_line.product_name
            or old_item.hs_code != new_line.hs_code
            or old_item.origin_country != new_line.origin_country
            or old_item.fulfillment_source != new_line.fulfillment_source
            or old_item.quantity != new_line.quantity
            or (old_item.unit or "EA") != new_line.unit
            or q2(old_item.unit_cost) != new_line.unit_cost
            or q2(old_item.unit_sell_price) != new_line.unit_sell_price
            or q2(old_item.line_cost) != new_line.line_cost
            or q2(old_item.line_sell) != new_line.line_sell
            or bool(old_item.origin_mismatch_flag) != new_line.origin_mismatch_flag
        ):
            return False
    return True


@router.get("", response_model=QuotationListResponse)
def list_quotations(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    case_id: int | None = Query(default=None, ge=1),
    status_filter: str | None = Query(default=None, alias="status"),
    is_below_min_margin: bool | None = Query(default=None),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuotationListResponse:
    """List quotations with pagination and filtering."""
    stmt = select(Quotation)
    if case_id is not None:
        stmt = stmt.where(Quotation.case_id == case_id)
    if status_filter is not None:
        stmt = stmt.where(Quotation.status == status_filter)
    if is_below_min_margin is not None:
        stmt = stmt.where(Quotation.is_below_min_margin == is_below_min_margin)

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    rows = list(
        db.execute(
            stmt.order_by(Quotation.created_at.desc(), Quotation.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )
    items_map = _load_quotation_items_map(db, [q.id for q in rows])
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    return QuotationListResponse(
        items=[serialize_quotation(q, items_map.get(q.id, [])) for q in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=QuotationResponse, status_code=status.HTTP_201_CREATED)
def create_quotation(
    payload: QuotationCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuotationResponse:
    """Create a customer quotation using deterministic Decimal pricing and transition case."""
    case = db.execute(select(RfqCase).where(RfqCase.id == payload.case_id)).scalar_one_or_none()
    if case is None:
        raise NotFoundError(
            f"RFQ case {payload.case_id} was not found.",
            details={"case_id": payload.case_id},
        )

    customer = _resolve_active_customer(db, case)

    validate_case_transition(
        db,
        case,
        CaseStatus.QUOTATION_PENDING_APPROVAL,
        actor_role=current_user.role,
        is_agent=False,
    )

    incoterms = (payload.incoterms or case.incoterms or "FOB Busan").strip()
    port_of_loading = (
        payload.port_of_loading or case.port_of_loading or "Busan, Republic of Korea"
    ).strip()
    port_of_discharge = (
        payload.port_of_discharge.strip() or None
        if payload.port_of_discharge is not None
        else case.port_of_discharge
    )
    (
        requires_manual_surcharge,
        surcharge_amount,
        surcharge_note,
        surcharge_confirmed,
    ) = _resolve_surcharge_terms(
        incoterms=incoterms,
        payload_surcharge_amount=payload.surcharge_amount,
        payload_surcharge_note=payload.surcharge_note,
        payload_surcharge_confirmed=payload.surcharge_confirmed,
        base_requires_manual_surcharge=bool(case.requires_manual_surcharge),
        base_surcharge_amount=q2(case.surcharge_amount),
        base_surcharge_note=case.surcharge_note,
        base_surcharge_confirmed=bool(case.surcharge_confirmed),
    )

    pricing = calculate_case_pricing(
        db,
        case.id,
        markup_rate_override=payload.markup_rate,
        surcharge_amount_override=surcharge_amount,
    )

    payment_terms = (
        payload.payment_terms
        or (customer.default_payment_terms if customer else None)
        or "T/T 30 days"
    ).strip()
    validity_days = payload.validity_days or get_setting_int(
        db,
        "quotation_validity_days",
        DEFAULT_QUOTATION_VALIDITY_DAYS,
    )
    valid_until = date.today() + timedelta(days=validity_days)

    existing_quotations = list(
        db.execute(
            select(Quotation)
            .where(Quotation.case_id == case.id)
            .order_by(Quotation.version.desc(), Quotation.id.desc())
        ).scalars()
    )
    active_statuses = (
        QuotationStatus.DRAFT.value,
        QuotationStatus.PENDING_APPROVAL.value,
    )
    latest_active = next(
        (q for q in existing_quotations if q.status in active_statuses),
        None,
    )
    if latest_active is not None:
        latest_active_items = list(
            db.execute(
                select(QuotationItem)
                .where(QuotationItem.quotation_id == latest_active.id)
                .order_by(QuotationItem.line_no.asc(), QuotationItem.id.asc())
            ).scalars()
        )
        compare_valid_until = (
            latest_active.valid_until if payload.validity_days is None else valid_until
        )
        if _quotation_matches_effective(
            existing=latest_active,
            existing_items=latest_active_items,
            incoterms=incoterms,
            port_of_loading=port_of_loading,
            port_of_discharge=port_of_discharge,
            requires_manual_surcharge=requires_manual_surcharge,
            surcharge_note=surcharge_note,
            surcharge_confirmed=surcharge_confirmed,
            payment_terms=payment_terms,
            valid_until=compare_valid_until,
            pricing=pricing,
        ):
            return serialize_quotation(latest_active, latest_active_items)

    if existing_quotations:
        for old_q in existing_quotations:
            if old_q.status in active_statuses:
                old_q.status = QuotationStatus.SUPERSEDED.value
                db.add(old_q)
        next_version = max(q.version for q in existing_quotations) + 1
        quotation_no = _build_versioned_quotation_no(
            existing_quotations[0].quotation_no,
            next_version,
        )
    else:
        next_version = 1
        quotation_no = generate_quotation_no(db)

    quotation = Quotation(
        quotation_no=quotation_no,
        case_id=case.id,
        version=next_version,
        status=QuotationStatus.PENDING_APPROVAL.value,
        currency="USD",
        incoterms=incoterms,
        port_of_loading=port_of_loading,
        port_of_discharge=port_of_discharge,
        delivery_terms=pricing.delivery_lead_time_text,
        payment_terms=payment_terms,
        valid_until=valid_until,
        applied_markup_rate=pricing.applied_markup_rate,
        total_cost=pricing.total_cost,
        total_sell=pricing.total_sell,
        surcharge_amount=pricing.surcharge_amount,
        surcharge_note=surcharge_note,
        grand_total=pricing.grand_total,
        gross_profit=pricing.gross_profit,
        gross_margin_rate=pricing.gross_margin_rate,
        min_gross_margin_threshold=pricing.min_gross_margin_rate,
        is_below_min_margin=pricing.is_below_min_margin,
        requires_manual_surcharge=requires_manual_surcharge,
        surcharge_confirmed=surcharge_confirmed,
        created_by=current_user.id,
    )
    db.add(quotation)
    db.flush()

    created_items: list[QuotationItem] = []
    for line in pricing.items:
        qi = QuotationItem(
            quotation_id=quotation.id,
            case_item_id=line.case_item_id,
            product_cache_id=line.product_cache_id,
            line_no=line.line_no,
            part_number=line.part_number,
            product_name=line.product_name,
            hs_code=line.hs_code,
            origin_country=line.origin_country,
            fulfillment_source=line.fulfillment_source,
            quantity=line.quantity,
            unit=line.unit,
            unit_cost=line.unit_cost,
            markup_rate=line.markup_rate,
            unit_sell_price=line.unit_sell_price,
            line_cost=line.line_cost,
            line_sell=line.line_sell,
            origin_mismatch_flag=line.origin_mismatch_flag,
        )
        db.add(qi)
        created_items.append(qi)

    # Keep case trade terms and surcharge confirmation aligned with active quotation
    case.incoterms = incoterms
    case.port_of_loading = port_of_loading
    case.port_of_discharge = port_of_discharge
    case.requires_manual_surcharge = requires_manual_surcharge
    case.surcharge_amount = pricing.surcharge_amount
    case.surcharge_note = surcharge_note
    case.surcharge_confirmed = surcharge_confirmed
    case.status = CaseStatus.QUOTATION_PENDING_APPROVAL
    db.add(case)
    db.flush()

    _, pdf_path = generate_quotation_pdf(
        quotation=quotation,
        items=created_items,
        case=case,
        customer=customer,
        persist=True,
    )
    quotation.pdf_storage_path = pdf_path
    db.add(quotation)

    db.commit()
    db.refresh(quotation)
    for qi in created_items:
        db.refresh(qi)
    return serialize_quotation(quotation, created_items)


@router.get("/{quotation_id}", response_model=QuotationResponse)
def get_quotation(
    quotation_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuotationResponse:
    """Retrieve quotation details including deterministic margin and line items."""
    quotation = db.execute(
        select(Quotation).where(Quotation.id == quotation_id)
    ).scalar_one_or_none()
    if quotation is None:
        raise NotFoundError(
            f"Quotation {quotation_id} was not found.",
            details={"quotation_id": quotation_id},
        )
    items = list(
        db.execute(
            select(QuotationItem)
            .where(QuotationItem.quotation_id == quotation.id)
            .order_by(QuotationItem.line_no.asc())
        ).scalars()
    )
    return serialize_quotation(quotation, items)


@router.patch("/{quotation_id}", response_model=QuotationResponse)
def revise_quotation(
    quotation_id: int,
    payload: QuotationPatchRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuotationResponse:
    """Immutable versioning revision: mark old quotation SUPERSEDED and create version + 1."""
    old_quotation = db.execute(
        select(Quotation).where(Quotation.id == quotation_id)
    ).scalar_one_or_none()
    if old_quotation is None:
        raise NotFoundError(
            f"Quotation {quotation_id} was not found.",
            details={"quotation_id": quotation_id},
        )

    case = db.execute(select(RfqCase).where(RfqCase.id == old_quotation.case_id)).scalar_one()

    if old_quotation.status not in (
        QuotationStatus.DRAFT.value,
        QuotationStatus.PENDING_APPROVAL.value,
        QuotationStatus.REJECTED.value,
    ):
        raise InvalidStateTransitionError(
            f"Quotation {old_quotation.quotation_no} with status '{old_quotation.status}' "
            "cannot be revised.",
            details={
                "quotation_id": old_quotation.id,
                "quotation_status": old_quotation.status,
            },
        )

    validate_case_transition(
        db,
        case,
        CaseStatus.QUOTATION_PENDING_APPROVAL,
        actor_role=current_user.role,
        is_agent=False,
    )
    customer = _resolve_active_customer(db, case)

    # Compute all target effective terms & pricing BEFORE superseding old_quotation
    incoterms = (
        payload.incoterms.strip() if payload.incoterms is not None else old_quotation.incoterms
    )
    port_of_loading = (
        payload.port_of_loading.strip()
        if payload.port_of_loading is not None
        else old_quotation.port_of_loading
    )
    port_of_discharge = (
        payload.port_of_discharge.strip() or None
        if payload.port_of_discharge is not None
        else old_quotation.port_of_discharge
    )
    (
        requires_manual_surcharge,
        surcharge_amount,
        surcharge_note,
        surcharge_confirmed,
    ) = _resolve_surcharge_terms(
        incoterms=incoterms,
        payload_surcharge_amount=payload.surcharge_amount,
        payload_surcharge_note=payload.surcharge_note,
        payload_surcharge_confirmed=payload.surcharge_confirmed,
        base_requires_manual_surcharge=bool(old_quotation.requires_manual_surcharge),
        base_surcharge_amount=q2(old_quotation.surcharge_amount),
        base_surcharge_note=old_quotation.surcharge_note,
        base_surcharge_confirmed=bool(old_quotation.surcharge_confirmed),
    )

    markup_override = (
        payload.markup_rate
        if payload.markup_rate is not None
        else old_quotation.applied_markup_rate
    )
    pricing = calculate_case_pricing(
        db,
        case.id,
        markup_rate_override=markup_override,
        surcharge_amount_override=surcharge_amount,
    )

    if payload.validity_days is not None:
        valid_until = date.today() + timedelta(days=payload.validity_days)
    else:
        valid_until = old_quotation.valid_until

    payment_terms = (
        payload.payment_terms.strip()
        if payload.payment_terms is not None
        else old_quotation.payment_terms
    )

    # Preserve version on no-op PATCH for active DRAFT/PENDING_APPROVAL quotations
    # (revising a REJECTED quotation always creates a new active PENDING_APPROVAL version)
    if old_quotation.status in (
        QuotationStatus.DRAFT.value,
        QuotationStatus.PENDING_APPROVAL.value,
    ):
        old_items = list(
            db.execute(
                select(QuotationItem)
                .where(QuotationItem.quotation_id == old_quotation.id)
                .order_by(QuotationItem.line_no.asc(), QuotationItem.id.asc())
            ).scalars()
        )
        if _quotation_matches_effective(
            existing=old_quotation,
            existing_items=old_items,
            incoterms=incoterms,
            port_of_loading=port_of_loading,
            port_of_discharge=port_of_discharge,
            requires_manual_surcharge=requires_manual_surcharge,
            surcharge_note=surcharge_note,
            surcharge_confirmed=surcharge_confirmed,
            payment_terms=payment_terms,
            valid_until=valid_until,
            pricing=pricing,
        ):
            return serialize_quotation(old_quotation, old_items)

    # Mark old quotation (and any other active draft/pending versions on this case) SUPERSEDED
    all_case_quotations = list(
        db.execute(select(Quotation).where(Quotation.case_id == case.id)).scalars()
    )
    for existing_q in all_case_quotations:
        if existing_q.id == old_quotation.id or existing_q.status in (
            QuotationStatus.DRAFT.value,
            QuotationStatus.PENDING_APPROVAL.value,
        ):
            existing_q.status = QuotationStatus.SUPERSEDED.value
            db.add(existing_q)

    new_version = max(q.version for q in all_case_quotations) + 1
    new_quotation_no = _build_versioned_quotation_no(old_quotation.quotation_no, new_version)

    new_quotation = Quotation(
        quotation_no=new_quotation_no,
        case_id=case.id,
        version=new_version,
        status=QuotationStatus.PENDING_APPROVAL.value,
        currency="USD",
        incoterms=incoterms,
        port_of_loading=port_of_loading,
        port_of_discharge=port_of_discharge,
        delivery_terms=pricing.delivery_lead_time_text,
        payment_terms=payment_terms,
        valid_until=valid_until,
        applied_markup_rate=pricing.applied_markup_rate,
        total_cost=pricing.total_cost,
        total_sell=pricing.total_sell,
        surcharge_amount=pricing.surcharge_amount,
        surcharge_note=surcharge_note,
        grand_total=pricing.grand_total,
        gross_profit=pricing.gross_profit,
        gross_margin_rate=pricing.gross_margin_rate,
        min_gross_margin_threshold=pricing.min_gross_margin_rate,
        is_below_min_margin=pricing.is_below_min_margin,
        requires_manual_surcharge=requires_manual_surcharge,
        surcharge_confirmed=surcharge_confirmed,
        created_by=current_user.id,
    )
    db.add(new_quotation)
    db.flush()

    created_items: list[QuotationItem] = []
    for line in pricing.items:
        qi = QuotationItem(
            quotation_id=new_quotation.id,
            case_item_id=line.case_item_id,
            product_cache_id=line.product_cache_id,
            line_no=line.line_no,
            part_number=line.part_number,
            product_name=line.product_name,
            hs_code=line.hs_code,
            origin_country=line.origin_country,
            fulfillment_source=line.fulfillment_source,
            quantity=line.quantity,
            unit=line.unit,
            unit_cost=line.unit_cost,
            markup_rate=line.markup_rate,
            unit_sell_price=line.unit_sell_price,
            line_cost=line.line_cost,
            line_sell=line.line_sell,
            origin_mismatch_flag=line.origin_mismatch_flag,
        )
        db.add(qi)
        created_items.append(qi)

    case.incoterms = incoterms
    case.port_of_loading = port_of_loading
    case.port_of_discharge = port_of_discharge
    case.requires_manual_surcharge = requires_manual_surcharge
    case.surcharge_amount = pricing.surcharge_amount
    case.surcharge_note = surcharge_note
    case.surcharge_confirmed = surcharge_confirmed
    db.add(case)
    db.flush()

    _, pdf_path = generate_quotation_pdf(
        quotation=new_quotation,
        items=created_items,
        case=case,
        customer=customer,
        persist=True,
    )
    new_quotation.pdf_storage_path = pdf_path
    db.add(new_quotation)

    db.commit()
    db.refresh(new_quotation)
    for qi in created_items:
        db.refresh(qi)
    return serialize_quotation(new_quotation, created_items)


@router.post("/{quotation_id}/approve", response_model=QuotationApproveResponse)
def approve_quotation(
    quotation_id: int,
    payload: QuotationApproveRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuotationApproveResponse:
    """Human-only quotation approval enforcing CIF surcharge and MANAGER low-margin RBAC."""
    quotation = db.execute(
        select(Quotation).where(Quotation.id == quotation_id)
    ).scalar_one_or_none()
    if quotation is None:
        raise NotFoundError(
            f"Quotation {quotation_id} was not found.",
            details={"quotation_id": quotation_id},
        )

    if quotation.status not in (
        QuotationStatus.DRAFT.value,
        QuotationStatus.PENDING_APPROVAL.value,
    ):
        raise InvalidStateTransitionError(
            f"Quotation {quotation.quotation_no} with status '{quotation.status}' "
            "cannot be approved.",
            details={
                "quotation_id": quotation.id,
                "quotation_status": quotation.status,
            },
        )

    case = db.execute(select(RfqCase).where(RfqCase.id == quotation.case_id)).scalar_one()

    # Authoritative DB-backed transition guard (enforces CIF surcharge & low-margin MANAGER RBAC)
    validate_case_transition(
        db,
        case,
        CaseStatus.APPROVED,
        actor_role=current_user.role,
        is_agent=False,
        quotation_id=quotation.id,
    )

    cleaned_comment = (payload.approval_comment or "").strip() or None
    if quotation.is_below_min_margin and not cleaned_comment:
        raise ValidationError(
            "A non-empty approval_comment is required when approving a below-minimum-margin "
            "quotation.",
            code="APPROVAL_COMMENT_REQUIRED",
            status_code=422,
            details={
                "quotation_id": quotation.id,
                "gross_margin_rate": format_money(quotation.gross_margin_rate),
                "min_gross_margin_rate": format_money(quotation.min_gross_margin_threshold),
            },
        )

    now_utc = datetime.now(UTC)
    quotation.status = QuotationStatus.APPROVED.value
    quotation.approved_by = current_user.id
    quotation.approved_at = now_utc
    quotation.approval_comment = cleaned_comment
    db.add(quotation)

    case.status = CaseStatus.APPROVED
    db.add(case)

    reply_email_draft_id: int | None = None
    if payload.generate_reply_email_draft:
        draft = create_email_draft(
            db,
            case=case,
            draft_type="CUSTOMER_QUOTATION_REPLY",
            quotation=quotation,
            created_by_user_id=current_user.id,
        )
        reply_email_draft_id = draft.id

    db.commit()
    db.refresh(quotation)

    return QuotationApproveResponse(
        quotation_id=quotation.id,
        quotation_no=quotation.quotation_no,
        version=quotation.version,
        status=quotation.status,
        approved_by=current_user.id,
        approved_role=current_user.role.value,
        approved_at=quotation.approved_at or now_utc,
        case_status=case.status.value,
        reply_email_draft_id=reply_email_draft_id,
    )


@router.post("/{quotation_id}/reject", response_model=QuotationRejectResponse)
def reject_quotation(
    quotation_id: int,
    payload: QuotationRejectRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuotationRejectResponse:
    """Human-only quotation rejection with optional case cancellation."""
    quotation = db.execute(
        select(Quotation).where(Quotation.id == quotation_id)
    ).scalar_one_or_none()
    if quotation is None:
        raise NotFoundError(
            f"Quotation {quotation_id} was not found.",
            details={"quotation_id": quotation_id},
        )

    if quotation.status not in (
        QuotationStatus.DRAFT.value,
        QuotationStatus.PENDING_APPROVAL.value,
    ):
        raise InvalidStateTransitionError(
            f"Quotation {quotation.quotation_no} with status '{quotation.status}' "
            "cannot be rejected.",
            details={"quotation_id": quotation.id, "quotation_status": quotation.status},
        )

    case = db.execute(select(RfqCase).where(RfqCase.id == quotation.case_id)).scalar_one()
    if case.status != CaseStatus.QUOTATION_PENDING_APPROVAL:
        raise InvalidStateTransitionError(
            f"Case {case.case_no} is in '{case.status.value}' status; "
            "quotation cannot be rejected.",
            details={"case_id": case.id, "current_status": case.status.value},
        )

    quotation.status = QuotationStatus.REJECTED.value
    quotation.approval_comment = payload.reject_reason
    db.add(quotation)

    if payload.cancel_case:
        validate_case_transition(
            db,
            case,
            CaseStatus.CANCELLED,
            actor_role=current_user.role,
            is_agent=False,
        )
        case.previous_status = case.status
        case.status = CaseStatus.CANCELLED
        case.cancel_reason = payload.reject_reason
        case.cancelled_by = current_user.id
        case.cancelled_at = datetime.now(UTC)
        db.add(case)

    db.commit()

    return QuotationRejectResponse(
        quotation_id=quotation.id,
        quotation_no=quotation.quotation_no,
        status=quotation.status,
        case_status=case.status.value,
    )


@router.get("/{quotation_id}/pdf")
def download_quotation_pdf(
    quotation_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Generate and stream the English Customer Quotation PDF."""
    quotation = db.execute(
        select(Quotation).where(Quotation.id == quotation_id)
    ).scalar_one_or_none()
    if quotation is None:
        raise NotFoundError(
            f"Quotation {quotation_id} was not found.",
            details={"quotation_id": quotation_id},
        )
    case = db.execute(select(RfqCase).where(RfqCase.id == quotation.case_id)).scalar_one()
    customer = (
        db.execute(select(Customer).where(Customer.id == case.customer_id)).scalar_one_or_none()
        if case.customer_id is not None
        else None
    )
    items = list(
        db.execute(
            select(QuotationItem)
            .where(QuotationItem.quotation_id == quotation.id)
            .order_by(QuotationItem.line_no.asc())
        ).scalars()
    )

    pdf_bytes, saved_path = generate_quotation_pdf(
        quotation=quotation,
        items=items,
        case=case,
        customer=customer,
        persist=True,
    )
    if saved_path and quotation.pdf_storage_path != saved_path:
        quotation.pdf_storage_path = saved_path
        db.add(quotation)
        db.commit()

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": pdf_content_disposition(quotation.quotation_no)},
    )
