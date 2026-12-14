"""Deterministic 8-state CaseStatus transition validator for TradeFlow AI."""

from app.core.errors import ConflictError, ForbiddenError, InvalidStateTransitionError
from app.models.enums import CaseStatus, UserRole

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
    case_id: int | None = None,
    previous_status: CaseStatus | None = None,
    actor_role: UserRole | None = None,
    is_agent: bool = False,
    has_pending_clarifications: bool = False,
    all_items_in_stock: bool | None = None,
    has_erp_synced_po: bool = False,
    is_below_min_margin: bool = False,
    requires_manual_surcharge: bool = False,
    surcharge_confirmed: bool = False,
    allow_clarification_to_srfq: bool = False,
) -> CaseStatus:
    """Validate a case state transition against structural, business, and RBAC guards.

    Raises:
        InvalidStateTransitionError (409): For illegal state transitions, terminal states,
            unresolved clarifications, stock-shortcut violations, or invalid clarification resume.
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

    # 2. AI Agent cannot perform human-only confirmations/approvals/cancellations
    if is_agent and target_status in HUMAN_ONLY_TARGET_STATES:
        raise ForbiddenError(
            f"AI Agent is not allowed to transition a case to '{target_status.value}'.",
            code="FORBIDDEN",
            details=base_details,
        )

    # 3. Structural state graph check
    if not can_transition(current_status, target_status):
        raise InvalidStateTransitionError(
            f"Invalid state transition from '{current_status.value}' to '{target_status.value}'.",
            details=base_details,
        )

    # 4. Cancellation RBAC guard: ORDERED + ERP_SYNCED PO requires MANAGER
    if target_status == CaseStatus.CANCELLED:
        if (
            current_status == CaseStatus.ORDERED
            and has_erp_synced_po
            and actor_role != UserRole.MANAGER
        ):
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

    # 5. Clarification resolution rules (NEEDS_CLARIFICATION -> previous_status)
    if current_status == CaseStatus.NEEDS_CLARIFICATION:
        if has_pending_clarifications:
            raise InvalidStateTransitionError(
                "Cannot leave NEEDS_CLARIFICATION while pending clarifications remain unresolved.",
                details={**base_details, "has_pending_clarifications": True},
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
        if has_pending_clarifications:
            raise InvalidStateTransitionError(
                f"Cannot transition from RECEIVED to '{target_status.value}' "
                "while unresolved clarifications exist.",
                details={**base_details, "has_pending_clarifications": True},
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

    # 7. Quotation approval guards (non-FOB surcharge confirmation & low-margin MANAGER guard)
    if (
        current_status == CaseStatus.QUOTATION_PENDING_APPROVAL
        and target_status == CaseStatus.APPROVED
    ):
        if requires_manual_surcharge and not surcharge_confirmed:
            raise ConflictError(
                "Manual surcharge must be confirmed before approving a non-FOB quotation.",
                code="SURCHARGE_NOT_CONFIRMED",
                details={
                    **base_details,
                    "requires_manual_surcharge": True,
                    "surcharge_confirmed": False,
                },
            )
        if is_below_min_margin and actor_role != UserRole.MANAGER:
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
