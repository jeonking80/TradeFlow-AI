"""Deterministic 8-state CaseStatus transition validator for TradeFlow AI."""

from __future__ import annotations

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, ForbiddenError, InvalidStateTransitionError
from app.models.agent import PendingClarification
from app.models.cases import RfqCase, RfqCaseItem
from app.models.enums import (
    CaseStatus,
    ClarificationStatus,
    FulfillmentSource,
    PurchaseOrderStatus,
    QuotationStatus,
    UserRole,
)
from app.models.trade_docs import PurchaseOrder, Quotation

TERMINAL_STATES: frozenset[CaseStatus] = frozenset(
    {
        CaseStatus.INVOICED,
        CaseStatus.CANCELLED,
    }
)

HUMAN_ONLY_TARGET_STATES: frozenset[CaseStatus] = frozenset(
    {
        CaseStatus.APPROVED,
        CaseStatus.ORDERED,
        CaseStatus.INVOICED,
        CaseStatus.CANCELLED,
    }
)

ALLOWED_TRANSITIONS: dict[CaseStatus, frozenset[CaseStatus]] = {
    CaseStatus.RECEIVED: frozenset(
        {
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.CANCELLED,
        }
    ),
    CaseStatus.NEEDS_CLARIFICATION: frozenset(
        {
            CaseStatus.RECEIVED,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            CaseStatus.CANCELLED,
        }
    ),
    CaseStatus.WAITING_SUPPLIER_QUOTES: frozenset(
        {
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.CANCELLED,
        }
    ),
    CaseStatus.QUOTATION_PENDING_APPROVAL: frozenset(
        {
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            CaseStatus.CANCELLED,
        }
    ),
    CaseStatus.APPROVED: frozenset(
        {
            CaseStatus.ORDERED,
            CaseStatus.CANCELLED,
        }
    ),
    CaseStatus.ORDERED: frozenset(
        {
            CaseStatus.INVOICED,
            CaseStatus.CANCELLED,
        }
    ),
    CaseStatus.INVOICED: frozenset(),
    CaseStatus.CANCELLED: frozenset(),
}


def get_allowed_transitions(current_status: CaseStatus) -> frozenset[CaseStatus]:
    """Return all structurally allowed next states from current_status."""
    return ALLOWED_TRANSITIONS[current_status]


def can_transition(current_status: CaseStatus, target_status: CaseStatus) -> bool:
    """Check whether a transition is structurally permitted in the 8-state graph."""
    return target_status in ALLOWED_TRANSITIONS[current_status]


def get_clarification_resume_status(previous_status: CaseStatus | None) -> CaseStatus:
    """Resolve the canonical status to restore when leaving NEEDS_CLARIFICATION."""
    if previous_status == CaseStatus.WAITING_SUPPLIER_QUOTES:
        return CaseStatus.WAITING_SUPPLIER_QUOTES
    return CaseStatus.RECEIVED


def validate_transition(
    current_status: CaseStatus,
    target_status: CaseStatus,
    *,
    is_agent: bool,
    case_id: int | None = None,
    previous_status: CaseStatus | None = None,
    actor_role: UserRole | None = None,
    has_pending_clarifications: bool | None = None,
    all_items_in_stock: bool | None = None,
    has_erp_synced_po: bool | None = None,
    is_below_min_margin: bool | None = None,
    requires_manual_surcharge: bool | None = None,
    surcharge_confirmed: bool | None = None,
    allow_clarification_to_srfq: bool = False,
) -> CaseStatus:
    """Validate a case state transition against structural, business, and RBAC guards.

    All guard flags default to ``None`` and FAIL CLOSED whenever a transition requires
    that guard so callers cannot accidentally bypass checks by omitting arguments.
    Prefer :func:`validate_case_transition` when a DB session and :class:`RfqCase` are
    available so all guards are queried authoritatively from PostgreSQL.

    Raises:
        InvalidStateTransitionError (409): For illegal state transitions, terminal states,
            unresolved or unverified clarifications, stock-shortcut violations, missing
            required guard flags, or invalid clarification resume targets.
        ConflictError (409): For unconfirmed manual CIF/non-FOB surcharge.
        ForbiddenError (403): For AI agent attempts on human-only transitions or STAFF attempts
            on MANAGER-only actions (low-margin approval, cancelling ORDERED + ERP_SYNCED PO).
    """
    base_details: dict[str, object] = {
        "current_status": current_status.value,
        "target_status": target_status.value,
        "allowed_transitions": sorted(s.value for s in ALLOWED_TRANSITIONS[current_status]),
    }
    if case_id is not None:
        base_details["case_id"] = case_id

    # 1. Terminal states are immutable
    if current_status in TERMINAL_STATES:
        raise InvalidStateTransitionError(
            f"Cannot transition from terminal status '{current_status.value}' "
            f"to '{target_status.value}'.",
            details=base_details,
        )

    # 2. Human-only targets forbid AI Agent AND require a valid human UserRole
    if target_status in HUMAN_ONLY_TARGET_STATES:
        if is_agent:
            raise ForbiddenError(
                f"AI Agent is not allowed to transition a case to '{target_status.value}'.",
                code="FORBIDDEN",
                details=base_details,
            )
        if not isinstance(actor_role, UserRole):
            raise ForbiddenError(
                "A human actor_role is required for human-only state transitions.",
                code="FORBIDDEN",
                details=base_details,
            )

    # 3. Structural state graph check
    if not can_transition(current_status, target_status):
        raise InvalidStateTransitionError(
            f"Invalid state transition from '{current_status.value}' to '{target_status.value}'.",
            details=base_details,
        )

    # 4. Cancellation RBAC guard: ORDERED + ERP_SYNCED PO requires MANAGER (fail-closed)
    if target_status == CaseStatus.CANCELLED:
        if current_status == CaseStatus.ORDERED:
            if has_erp_synced_po is None:
                if actor_role != UserRole.MANAGER:
                    raise ForbiddenError(
                        "Cancelling an ORDERED case requires verifying ERP PO sync state "
                        "or MANAGER approval.",
                        code="MANAGER_APPROVAL_REQUIRED",
                        details={
                            **base_details,
                            "has_erp_synced_po": None,
                            "required_role": UserRole.MANAGER.value,
                        },
                    )
                raise InvalidStateTransitionError(
                    "has_erp_synced_po must be explicitly evaluated before cancelling an ORDERED "
                    "case.",
                    details={**base_details, "has_erp_synced_po": None},
                )
            if has_erp_synced_po is True and actor_role != UserRole.MANAGER:
                raise ForbiddenError(
                    "Cancelling an ORDERED case with an ERP-synced PO requires MANAGER approval.",
                    code="MANAGER_APPROVAL_REQUIRED",
                    details={
                        **base_details,
                        "has_erp_synced_po": True,
                        "required_role": UserRole.MANAGER.value,
                    },
                )
        return target_status

    # 5. Clarification resolution rules (NEEDS_CLARIFICATION -> previous_status, fail-closed)
    if current_status == CaseStatus.NEEDS_CLARIFICATION:
        if has_pending_clarifications is not False:
            msg = (
                "Cannot leave NEEDS_CLARIFICATION while pending clarifications remain unresolved."
                if has_pending_clarifications is True
                else "has_pending_clarifications must be explicitly verified as False before "
                "leaving NEEDS_CLARIFICATION."
            )
            raise InvalidStateTransitionError(
                msg,
                details={**base_details, "has_pending_clarifications": has_pending_clarifications},
            )
        expected_resume = get_clarification_resume_status(previous_status)
        if target_status != expected_resume:
            # T6 exception: allow RECEIVED-origin clarification -> WAITING_SUPPLIER_QUOTES
            # only when explicitly triggered by SRFQ creation after supplier assignment.
            is_valid_t6 = (
                expected_resume == CaseStatus.RECEIVED
                and target_status == CaseStatus.WAITING_SUPPLIER_QUOTES
                and allow_clarification_to_srfq
            )
            if not is_valid_t6:
                raise InvalidStateTransitionError(
                    f"Case must resume to previous_status '{expected_resume.value}' "
                    f"instead of '{target_status.value}'.",
                    details={
                        **base_details,
                        "previous_status": previous_status.value if previous_status else None,
                        "expected_resume_status": expected_resume.value,
                    },
                )
        return target_status

    # 6. Leaving RECEIVED requires no pending clarifications; shortcut requires all items in stock
    if current_status == CaseStatus.RECEIVED and target_status in {
        CaseStatus.WAITING_SUPPLIER_QUOTES,
        CaseStatus.QUOTATION_PENDING_APPROVAL,
    }:
        if has_pending_clarifications is not False:
            msg = (
                f"Cannot transition from RECEIVED to '{target_status.value}' "
                "while unresolved clarifications exist."
                if has_pending_clarifications is True
                else f"has_pending_clarifications must be explicitly verified as False before "
                f"transitioning from RECEIVED to '{target_status.value}'."
            )
            raise InvalidStateTransitionError(
                msg,
                details={**base_details, "has_pending_clarifications": has_pending_clarifications},
            )
        if (
            target_status == CaseStatus.QUOTATION_PENDING_APPROVAL
            and all_items_in_stock is not True
        ):
            raise InvalidStateTransitionError(
                "Direct shortcut RECEIVED -> QUOTATION_PENDING_APPROVAL requires "
                "all items to be fulfilled from INVENTORY.",
                details={**base_details, "all_items_in_stock": all_items_in_stock},
            )
        return target_status

    # 7. Quotation approval guards (fail-closed on omitted margin or surcharge flags)
    if (
        current_status == CaseStatus.QUOTATION_PENDING_APPROVAL
        and target_status == CaseStatus.APPROVED
    ):
        if requires_manual_surcharge is None:
            raise InvalidStateTransitionError(
                "requires_manual_surcharge must be explicitly evaluated before approving a "
                "quotation.",
                details={**base_details, "requires_manual_surcharge": None},
            )
        if requires_manual_surcharge is True and surcharge_confirmed is not True:
            raise ConflictError(
                "Manual surcharge must be confirmed before approving a non-FOB quotation.",
                code="SURCHARGE_NOT_CONFIRMED",
                details={
                    **base_details,
                    "requires_manual_surcharge": True,
                    "surcharge_confirmed": surcharge_confirmed,
                },
            )
        if is_below_min_margin is None:
            raise InvalidStateTransitionError(
                "is_below_min_margin must be explicitly evaluated before approving a quotation.",
                details={**base_details, "is_below_min_margin": None},
            )
        if is_below_min_margin is True and actor_role != UserRole.MANAGER:
            raise ForbiddenError(
                "Approving a quotation below minimum gross margin requires MANAGER role.",
                code="MANAGER_APPROVAL_REQUIRED",
                details={
                    **base_details,
                    "is_below_min_margin": True,
                    "required_role": UserRole.MANAGER.value,
                },
            )
        return target_status

    return target_status


def validate_case_transition(
    db: Session,
    case: RfqCase,
    target_status: CaseStatus,
    *,
    is_agent: bool,
    actor_role: UserRole | None = None,
    quotation_id: int | None = None,
    allow_clarification_to_srfq: bool = False,
) -> CaseStatus:
    """Authoritative DB-backed transition guard querying all state flags from PostgreSQL."""
    has_pending_clarifications = bool(
        db.execute(
            select(
                exists().where(
                    PendingClarification.case_id == case.id,
                    PendingClarification.status == ClarificationStatus.PENDING.value,
                )
            )
        ).scalar()
    )

    item_sources = list(
        db.execute(
            select(RfqCaseItem.fulfillment_source).where(RfqCaseItem.case_id == case.id)
        ).scalars()
    )
    all_items_in_stock = bool(item_sources) and all(
        source == FulfillmentSource.INVENTORY.value for source in item_sources
    )

    has_erp_synced_po = bool(
        db.execute(
            select(
                exists().where(
                    PurchaseOrder.case_id == case.id,
                    PurchaseOrder.status == PurchaseOrderStatus.ERP_SYNCED.value,
                )
            )
        ).scalar()
    )

    is_below_min_margin: bool | None = None
    requires_manual_surcharge: bool | None = None
    surcharge_confirmed: bool | None = None

    if (
        case.status == CaseStatus.QUOTATION_PENDING_APPROVAL
        and target_status == CaseStatus.APPROVED
    ):
        active_statuses = (
            QuotationStatus.DRAFT.value,
            QuotationStatus.PENDING_APPROVAL.value,
        )
        if quotation_id is not None:
            quotation = db.execute(
                select(Quotation).where(
                    Quotation.id == quotation_id,
                    Quotation.case_id == case.id,
                    Quotation.status.in_(active_statuses),
                )
            ).scalar_one_or_none()
        else:
            quotation = db.execute(
                select(Quotation)
                .where(
                    Quotation.case_id == case.id,
                    Quotation.status.in_(active_statuses),
                )
                .order_by(Quotation.version.desc(), Quotation.id.desc())
                .limit(1)
            ).scalar_one_or_none()

        if quotation is not None:
            is_below_min_margin = bool(quotation.is_below_min_margin)
            case_req = bool(case.requires_manual_surcharge)
            quo_req = bool(quotation.requires_manual_surcharge)
            requires_manual_surcharge = case_req or quo_req
            if not requires_manual_surcharge:
                surcharge_confirmed = False
            elif case_req and quo_req:
                surcharge_confirmed = bool(
                    case.surcharge_confirmed and quotation.surcharge_confirmed
                )
            elif case_req:
                surcharge_confirmed = bool(case.surcharge_confirmed)
            else:
                surcharge_confirmed = bool(quotation.surcharge_confirmed)

    return validate_transition(
        case.status,
        target_status,
        case_id=case.id,
        previous_status=case.previous_status,
        actor_role=actor_role,
        is_agent=is_agent,
        has_pending_clarifications=has_pending_clarifications,
        all_items_in_stock=all_items_in_stock,
        has_erp_synced_po=has_erp_synced_po,
        is_below_min_margin=is_below_min_margin,
        requires_manual_surcharge=requires_manual_surcharge,
        surcharge_confirmed=surcharge_confirmed,
        allow_clarification_to_srfq=allow_clarification_to_srfq,
    )
