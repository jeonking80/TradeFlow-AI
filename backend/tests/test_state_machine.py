"""Unit tests for the 8-state TradeFlow CaseStatus state machine."""

import pytest

from app.core.errors import ConflictError, ForbiddenError, InvalidStateTransitionError
from app.core.state_machine import (
    get_clarification_resume_status,
    validate_transition,
)
from app.models.enums import CaseStatus, UserRole


def test_standard_procurement_happy_path() -> None:
    assert (
        validate_transition(CaseStatus.RECEIVED, CaseStatus.WAITING_SUPPLIER_QUOTES)
        == CaseStatus.WAITING_SUPPLIER_QUOTES
    )
    assert (
        validate_transition(
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
        )
        == CaseStatus.QUOTATION_PENDING_APPROVAL
    )
    # Self-transition for quotation version + 1 revision
    assert (
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
        )
        == CaseStatus.QUOTATION_PENDING_APPROVAL
    )
    assert (
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.STAFF,
        )
        == CaseStatus.APPROVED
    )
    assert (
        validate_transition(
            CaseStatus.APPROVED,
            CaseStatus.ORDERED,
            actor_role=UserRole.STAFF,
        )
        == CaseStatus.ORDERED
    )
    assert (
        validate_transition(
            CaseStatus.ORDERED,
            CaseStatus.INVOICED,
            actor_role=UserRole.STAFF,
        )
        == CaseStatus.INVOICED
    )


def test_stock_sufficient_shortcut_is_fail_closed() -> None:
    # Explicitly True -> allowed
    assert (
        validate_transition(
            CaseStatus.RECEIVED,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            all_items_in_stock=True,
        )
        == CaseStatus.QUOTATION_PENDING_APPROVAL
    )

    # Explicitly False -> 409
    with pytest.raises(InvalidStateTransitionError) as exc_false:
        validate_transition(
            CaseStatus.RECEIVED,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            all_items_in_stock=False,
        )
    assert exc_false.value.status_code == 409

    # Omitted / None (fail-closed) -> 409
    with pytest.raises(InvalidStateTransitionError) as exc_none:
        validate_transition(
            CaseStatus.RECEIVED,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
        )
    assert exc_none.value.status_code == 409


def test_clarification_pause_and_resume_to_previous_status() -> None:
    # From RECEIVED -> NEEDS_CLARIFICATION -> RECEIVED
    assert (
        validate_transition(CaseStatus.RECEIVED, CaseStatus.NEEDS_CLARIFICATION)
        == CaseStatus.NEEDS_CLARIFICATION
    )
    assert get_clarification_resume_status(CaseStatus.RECEIVED) == CaseStatus.RECEIVED
    assert (
        validate_transition(
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.RECEIVED,
            previous_status=CaseStatus.RECEIVED,
            has_pending_clarifications=False,
        )
        == CaseStatus.RECEIVED
    )

    # From WAITING_SUPPLIER_QUOTES -> NEEDS_CLARIFICATION -> WAITING_SUPPLIER_QUOTES
    assert (
        validate_transition(CaseStatus.WAITING_SUPPLIER_QUOTES, CaseStatus.NEEDS_CLARIFICATION)
        == CaseStatus.NEEDS_CLARIFICATION
    )
    assert (
        get_clarification_resume_status(CaseStatus.WAITING_SUPPLIER_QUOTES)
        == CaseStatus.WAITING_SUPPLIER_QUOTES
    )
    assert (
        validate_transition(
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            previous_status=CaseStatus.WAITING_SUPPLIER_QUOTES,
            has_pending_clarifications=False,
        )
        == CaseStatus.WAITING_SUPPLIER_QUOTES
    )

    # Cannot resume to wrong status when previous_status was WAITING_SUPPLIER_QUOTES
    with pytest.raises(InvalidStateTransitionError) as wrong_resume:
        validate_transition(
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.RECEIVED,
            previous_status=CaseStatus.WAITING_SUPPLIER_QUOTES,
        )
    assert wrong_resume.value.status_code == 409

    # Cannot leave NEEDS_CLARIFICATION while unresolved clarifications exist
    with pytest.raises(InvalidStateTransitionError) as unresolved:
        validate_transition(
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.RECEIVED,
            previous_status=CaseStatus.RECEIVED,
            has_pending_clarifications=True,
        )
    assert unresolved.value.status_code == 409

    # T6: RECEIVED-origin clarification -> WAITING_SUPPLIER_QUOTES when SRFQ created
    assert (
        validate_transition(
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            previous_status=CaseStatus.RECEIVED,
            allow_clarification_to_srfq=True,
        )
        == CaseStatus.WAITING_SUPPLIER_QUOTES
    )


def test_cancel_from_non_terminal_and_ordered_erp_synced_rbac_guard() -> None:
    for status in (
        CaseStatus.RECEIVED,
        CaseStatus.NEEDS_CLARIFICATION,
        CaseStatus.WAITING_SUPPLIER_QUOTES,
        CaseStatus.QUOTATION_PENDING_APPROVAL,
        CaseStatus.APPROVED,
        CaseStatus.ORDERED,
    ):
        assert (
            validate_transition(
                status,
                CaseStatus.CANCELLED,
                actor_role=UserRole.STAFF,
                has_erp_synced_po=False,
            )
            == CaseStatus.CANCELLED
        )

    # ORDERED with ERP_SYNCED PO: STAFF blocked (403), MANAGER allowed
    with pytest.raises(ForbiddenError) as staff_cancel_err:
        validate_transition(
            CaseStatus.ORDERED,
            CaseStatus.CANCELLED,
            actor_role=UserRole.STAFF,
            has_erp_synced_po=True,
        )
    assert staff_cancel_err.value.status_code == 403
    assert staff_cancel_err.value.code == "MANAGER_APPROVAL_REQUIRED"

    assert (
        validate_transition(
            CaseStatus.ORDERED,
            CaseStatus.CANCELLED,
            actor_role=UserRole.MANAGER,
            has_erp_synced_po=True,
        )
        == CaseStatus.CANCELLED
    )


def test_low_margin_surcharge_fail_closed_and_agent_guards() -> None:
    # Low-margin approval: STAFF -> 403, MANAGER -> allowed
    with pytest.raises(ForbiddenError) as margin_err:
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.STAFF,
            is_below_min_margin=True,
        )
    assert margin_err.value.status_code == 403
    assert margin_err.value.code == "MANAGER_APPROVAL_REQUIRED"

    assert (
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.MANAGER,
            is_below_min_margin=True,
        )
        == CaseStatus.APPROVED
    )

    # Non-FOB surcharge fails closed by default (surcharge_confirmed defaults to False) -> 409
    with pytest.raises(ConflictError) as surcharge_default_err:
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.MANAGER,
            requires_manual_surcharge=True,
        )
    assert surcharge_default_err.value.status_code == 409
    assert surcharge_default_err.value.code == "SURCHARGE_NOT_CONFIRMED"

    # Confirmed manual surcharge -> allowed
    assert (
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.STAFF,
            requires_manual_surcharge=True,
            surcharge_confirmed=True,
        )
        == CaseStatus.APPROVED
    )

    # AI Agent blocked with 403 on ALL human-only targets — including skipped transitions
    for from_status, to_status in (
        (CaseStatus.RECEIVED, CaseStatus.APPROVED),
        (CaseStatus.RECEIVED, CaseStatus.ORDERED),
        (CaseStatus.RECEIVED, CaseStatus.INVOICED),
        (CaseStatus.QUOTATION_PENDING_APPROVAL, CaseStatus.APPROVED),
        (CaseStatus.APPROVED, CaseStatus.ORDERED),
        (CaseStatus.ORDERED, CaseStatus.INVOICED),
        (CaseStatus.RECEIVED, CaseStatus.CANCELLED),
    ):
        with pytest.raises(ForbiddenError) as agent_err:
            validate_transition(from_status, to_status, is_agent=True)
        assert agent_err.value.status_code == 403


@pytest.mark.parametrize(
    ("from_status", "to_status"),
    [
        (CaseStatus.RECEIVED, CaseStatus.APPROVED),
        (CaseStatus.RECEIVED, CaseStatus.ORDERED),
        (CaseStatus.RECEIVED, CaseStatus.INVOICED),
        (CaseStatus.NEEDS_CLARIFICATION, CaseStatus.QUOTATION_PENDING_APPROVAL),
        (CaseStatus.WAITING_SUPPLIER_QUOTES, CaseStatus.APPROVED),
        (CaseStatus.QUOTATION_PENDING_APPROVAL, CaseStatus.ORDERED),
        (CaseStatus.QUOTATION_PENDING_APPROVAL, CaseStatus.INVOICED),
        (CaseStatus.APPROVED, CaseStatus.INVOICED),
        (CaseStatus.INVOICED, CaseStatus.CANCELLED),
        (CaseStatus.INVOICED, CaseStatus.RECEIVED),
        (CaseStatus.CANCELLED, CaseStatus.RECEIVED),
        (CaseStatus.CANCELLED, CaseStatus.INVOICED),
    ],
)
def test_illegal_and_terminal_transitions_raise_409(
    from_status: CaseStatus,
    to_status: CaseStatus,
) -> None:
    with pytest.raises(InvalidStateTransitionError) as exc_info:
        validate_transition(from_status, to_status, actor_role=UserRole.MANAGER)
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "INVALID_STATE_TRANSITION"
