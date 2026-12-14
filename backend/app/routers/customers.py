"""Overseas customer management router (SoT: TradeFlow AI DB)."""

from __future__ import annotations

import math
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.security import get_current_user, require_manager
from app.db import get_db
from app.models.cases import RfqCase
from app.models.enums import UserRole
from app.models.master import Customer, User
from app.schemas.customers import (
    CustomerApproveRequest,
    CustomerApproveResponse,
    CustomerCreateRequest,
    CustomerDetailResponse,
    CustomerListResponse,
    CustomerResponse,
    CustomerStatus,
    CustomerUpdateRequest,
)

router = APIRouter(prefix="/customers", tags=["customers"])


def _is_postgresql(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


@router.get("", response_model=CustomerListResponse)
def list_customers(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status_filter: CustomerStatus | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=200),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CustomerListResponse:
    """List overseas customers with pagination, status filtering, and fuzzy search."""
    stmt = select(Customer)

    if status_filter is not None:
        stmt = stmt.where(Customer.status == status_filter)

    q_clean = q.strip() if q else ""
    if q_clean:
        pattern = f"%{q_clean}%"
        ilike_pred = or_(
            Customer.company_name.ilike(pattern),
            Customer.country.ilike(pattern),
            Customer.contact_name.ilike(pattern),
            Customer.contact_email.ilike(pattern),
        )
        if _is_postgresql(db):
            sim_expr = func.similarity(Customer.company_name, q_clean)
            stmt = stmt.where(or_(ilike_pred, sim_expr > 0.15))
            order_clauses = (sim_expr.desc(), Customer.id.desc())
        else:
            stmt = stmt.where(ilike_pred)
            order_clauses = (Customer.id.desc(),)
    else:
        order_clauses = (Customer.created_at.desc(), Customer.id.desc())

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    rows = list(db.execute(stmt.order_by(*order_clauses).offset(offset).limit(page_size)).scalars())
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    return CustomerListResponse(
        items=[CustomerResponse.model_validate(c) for c in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
def create_customer(
    payload: CustomerCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CustomerResponse:
    """Create a new overseas customer with role-enforced activation rules.

    - STAFF: may only create DRAFT customers (requesting status='ACTIVE' yields 403).
    - MANAGER: defaults to ACTIVE (stamping approved_by/approved_at) or honors DRAFT.
    """
    if current_user.role != UserRole.MANAGER:
        if payload.status == "ACTIVE":
            raise ForbiddenError(
                "Only MANAGER can create an ACTIVE customer directly; "
                "STAFF may create DRAFT customers only.",
                code="MANAGER_APPROVAL_REQUIRED",
                details={
                    "current_role": current_user.role.value,
                    "requested_status": "ACTIVE",
                },
            )
        effective_status: CustomerStatus = "DRAFT"
        is_new = True
        approved_by: int | None = None
        approved_at: datetime | None = None
    else:
        effective_status = payload.status if payload.status is not None else "ACTIVE"
        is_new = (
            payload.is_new_customer
            if payload.is_new_customer is not None
            else effective_status == "DRAFT"
        )
        if effective_status == "ACTIVE":
            approved_by = current_user.id
            approved_at = datetime.now(UTC)
        else:
            approved_by = None
            approved_at = None

    existing = db.execute(
        select(Customer).where(func.lower(Customer.company_name) == payload.company_name.lower())
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(
            f"Customer '{payload.company_name}' already exists.",
            code="DUPLICATE_CUSTOMER",
            details={"company_name": payload.company_name, "existing_customer_id": existing.id},
        )

    customer = Customer(
        company_name=payload.company_name,
        country=payload.country,
        contact_name=payload.contact_name,
        contact_email=payload.contact_email,
        phone=payload.phone,
        default_incoterms=payload.default_incoterms,
        default_payment_terms=payload.default_payment_terms,
        status=effective_status,
        is_new_customer=is_new,
        approved_by=approved_by,
        approved_at=approved_at,
        notes=payload.notes,
    )
    db.add(customer)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            f"Customer '{payload.company_name}' already exists.",
            code="DUPLICATE_CUSTOMER",
            details={"company_name": payload.company_name},
        ) from exc
    db.refresh(customer)
    return CustomerResponse.model_validate(customer)


@router.get("/{customer_id}", response_model=CustomerDetailResponse)
def get_customer(
    customer_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CustomerDetailResponse:
    """Retrieve customer profile detail including count of linked RFQ cases."""
    customer = db.execute(select(Customer).where(Customer.id == customer_id)).scalar_one_or_none()
    if customer is None:
        raise NotFoundError(
            f"Customer {customer_id} was not found.",
            details={"customer_id": customer_id},
        )

    rfq_case_count = int(
        db.execute(
            select(func.count()).select_from(RfqCase).where(RfqCase.customer_id == customer.id)
        ).scalar_one()
    )
    base = CustomerResponse.model_validate(customer)
    return CustomerDetailResponse(**base.model_dump(), rfq_case_count=rfq_case_count)


@router.patch("/{customer_id}", response_model=CustomerResponse)
def update_customer(
    customer_id: int,
    payload: CustomerUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CustomerResponse:
    """Update customer profile fields with strict RBAC guards on status transitions.

    Security guards:
    - Any status change from DRAFT (to ACTIVE or INACTIVE) via PATCH is forbidden;
      activating a DRAFT customer must go through POST /api/v1/customers/{id}/approve.
    - Activating an unapproved customer (approved_by is None) via INACTIVE -> ACTIVE is forbidden.
    - Changing status of an already-approved customer via PATCH requires MANAGER role.
    """
    customer = db.execute(select(Customer).where(Customer.id == customer_id)).scalar_one_or_none()
    if customer is None:
        raise NotFoundError(
            f"Customer {customer_id} was not found.",
            details={"customer_id": customer_id},
        )

    fields_set = payload.model_fields_set
    if "status" in fields_set and payload.status is not None and payload.status != customer.status:
        if customer.status == "DRAFT":
            raise ForbiddenError(
                "Changing status of a DRAFT customer via PATCH is forbidden; "
                "use POST /api/v1/customers/{customer_id}/approve with MANAGER role.",
                code="MANAGER_APPROVAL_REQUIRED",
                details={
                    "customer_id": customer_id,
                    "current_status": customer.status,
                    "requested_status": payload.status,
                },
            )
        if payload.status == "ACTIVE" and customer.approved_by is None:
            raise ForbiddenError(
                "Activating an unapproved customer requires MANAGER approval via "
                "POST /api/v1/customers/{customer_id}/approve.",
                code="MANAGER_APPROVAL_REQUIRED",
                details={
                    "customer_id": customer_id,
                    "current_status": customer.status,
                    "requested_status": payload.status,
                },
            )
        if current_user.role != UserRole.MANAGER:
            raise ForbiddenError(
                "Only MANAGER can change customer status.",
                code="MANAGER_APPROVAL_REQUIRED",
                details={
                    "customer_id": customer_id,
                    "current_role": current_user.role.value,
                    "current_status": customer.status,
                    "requested_status": payload.status,
                },
            )

    if "company_name" in fields_set and payload.company_name is not None:
        if payload.company_name.lower() != customer.company_name.lower():
            duplicate = db.execute(
                select(Customer).where(
                    func.lower(Customer.company_name) == payload.company_name.lower(),
                    Customer.id != customer.id,
                )
            ).scalar_one_or_none()
            if duplicate is not None:
                raise ConflictError(
                    f"Customer '{payload.company_name}' already exists.",
                    code="DUPLICATE_CUSTOMER",
                    details={"company_name": payload.company_name},
                )
        customer.company_name = payload.company_name

    if "country" in fields_set:
        customer.country = payload.country
    if "contact_name" in fields_set:
        customer.contact_name = payload.contact_name
    if "contact_email" in fields_set:
        customer.contact_email = payload.contact_email
    if "phone" in fields_set:
        customer.phone = payload.phone
    if "default_incoterms" in fields_set and payload.default_incoterms is not None:
        customer.default_incoterms = payload.default_incoterms
    if "default_payment_terms" in fields_set and payload.default_payment_terms is not None:
        customer.default_payment_terms = payload.default_payment_terms
    if "notes" in fields_set:
        customer.notes = payload.notes
    if "status" in fields_set and payload.status is not None:
        customer.status = payload.status

    db.add(customer)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            f"Customer '{customer.company_name}' already exists.",
            code="DUPLICATE_CUSTOMER",
            details={"company_name": customer.company_name},
        ) from exc
    db.refresh(customer)
    return CustomerResponse.model_validate(customer)


@router.post("/{customer_id}/approve", response_model=CustomerApproveResponse)
def approve_customer(
    customer_id: int,
    payload: CustomerApproveRequest | None = None,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
) -> CustomerApproveResponse:
    """Human-only MANAGER approval activating a DRAFT customer."""
    customer = db.execute(select(Customer).where(Customer.id == customer_id)).scalar_one_or_none()
    if customer is None:
        raise NotFoundError(
            f"Customer {customer_id} was not found.",
            details={"customer_id": customer_id},
        )

    if customer.status != "DRAFT":
        raise ConflictError(
            f"Customer {customer_id} is in '{customer.status}' status and cannot be approved.",
            code="INVALID_STATE_TRANSITION",
            details={
                "customer_id": customer_id,
                "current_status": customer.status,
                "allowed_from_statuses": ["DRAFT"],
            },
        )

    approved_at = datetime.now(UTC)
    customer.status = "ACTIVE"
    customer.approved_by = current_user.id
    customer.approved_at = approved_at

    if payload is not None:
        if payload.default_payment_terms is not None:
            customer.default_payment_terms = payload.default_payment_terms
        if payload.notes is not None:
            customer.notes = payload.notes

    db.add(customer)
    db.commit()
    db.refresh(customer)

    return CustomerApproveResponse(
        id=customer.id,
        customer_id=customer.id,
        company_name=customer.company_name,
        country=customer.country,
        contact_email=customer.contact_email,
        status=customer.status,
        default_payment_terms=customer.default_payment_terms,
        notes=customer.notes,
        approved_by=current_user.id,
        approved_role=current_user.role.value,
        approved_at=customer.approved_at or approved_at,
    )
