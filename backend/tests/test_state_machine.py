"""Unit & DB-backed tests for the 8-state TradeFlow CaseStatus state machine."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, ForbiddenError, InvalidStateTransitionError
from app.core.state_machine import (
    HUMAN_ONLY_TARGET_STATES,
    get_clarification_resume_status,
    validate_case_transition,
    validate_transition,
)
from app.models.agent import PendingClarification
from app.models.cases import RfqCase, RfqCaseItem
from app.models.enums import CaseStatus, UserRole
from app.models.master import User
from app.models.trade_docs import PurchaseOrder, Quotation


def test_standard_procurement_happy_path() -> None:
    assert (
        validate_transition(
            CaseStatus.RECEIVED,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            has_pending_clarifications=False,
            is_agent=False,
        )
        == CaseStatus.WAITING_SUPPLIER_QUOTES
    )
    assert (
        validate_transition(
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            is_agent=False,
        )
        == CaseStatus.QUOTATION_PENDING_APPROVAL
    )
    # Self-transition for quotation version + 1 revision
    assert (
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            is_agent=False,
        )
        == CaseStatus.QUOTATION_PENDING_APPROVAL
    )
    assert (
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.STAFF,
            is_agent=False,
            is_below_min_margin=False,
            requires_manual_surcharge=False,
        )
        == CaseStatus.APPROVED
    )
    assert (
        validate_transition(
            CaseStatus.APPROVED,
            CaseStatus.ORDERED,
            actor_role=UserRole.STAFF,
            is_agent=False,
        )
        == CaseStatus.ORDERED
    )
    assert (
        validate_transition(
            CaseStatus.ORDERED,
            CaseStatus.INVOICED,
            actor_role=UserRole.STAFF,
            is_agent=False,
        )
        == CaseStatus.INVOICED
    )


def test_stock_sufficient_shortcut_is_fail_closed() -> None:
    # Explicitly True + has_pending_clarifications=False -> allowed
    assert (
        validate_transition(
            CaseStatus.RECEIVED,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            has_pending_clarifications=False,
            all_items_in_stock=True,
            is_agent=False,
        )
        == CaseStatus.QUOTATION_PENDING_APPROVAL
    )

    # Explicitly False -> 409
    with pytest.raises(InvalidStateTransitionError) as exc_false:
        validate_transition(
            CaseStatus.RECEIVED,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            has_pending_clarifications=False,
            all_items_in_stock=False,
            is_agent=False,
        )
    assert exc_false.value.status_code == 409

    # Omitted all_items_in_stock (fail-closed) -> 409
    with pytest.raises(InvalidStateTransitionError) as exc_none:
        validate_transition(
            CaseStatus.RECEIVED,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            has_pending_clarifications=False,
            is_agent=False,
        )
    assert exc_none.value.status_code == 409

    # Omitted has_pending_clarifications even with all_items_in_stock=True -> 409
    with pytest.raises(InvalidStateTransitionError) as exc_clar_none:
        validate_transition(
            CaseStatus.RECEIVED,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            all_items_in_stock=True,
            is_agent=False,
        )
    assert exc_clar_none.value.status_code == 409


def test_omitted_guards_fail_closed_across_all_guarded_transitions() -> None:
    """Omitting ANY required guard flag (None) must fail closed rather than silently passing."""
    # RECEIVED -> WAITING_SUPPLIER_QUOTES without has_pending_clarifications -> 409
    with pytest.raises(InvalidStateTransitionError) as r_srfq:
        validate_transition(
            CaseStatus.RECEIVED,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            is_agent=False,
        )
    assert r_srfq.value.status_code == 409

    # NEEDS_CLARIFICATION -> RECEIVED without has_pending_clarifications -> 409
    with pytest.raises(InvalidStateTransitionError) as c_res:
        validate_transition(
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.RECEIVED,
            previous_status=CaseStatus.RECEIVED,
            is_agent=False,
        )
    assert c_res.value.status_code == 409

    # QUOTATION_PENDING_APPROVAL -> APPROVED omitting both flags -> 409 (even for MANAGER)
    with pytest.raises(InvalidStateTransitionError) as app_both:
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.MANAGER,
            is_agent=False,
        )
    assert app_both.value.status_code == 409

    # QUOTATION_PENDING_APPROVAL -> APPROVED omitting is_below_min_margin -> 409
    with pytest.raises(InvalidStateTransitionError) as app_margin:
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.STAFF,
            is_agent=False,
            requires_manual_surcharge=False,
        )
    assert app_margin.value.status_code == 409

    # QUOTATION_PENDING_APPROVAL -> APPROVED omitting requires_manual_surcharge -> 409
    with pytest.raises(InvalidStateTransitionError) as app_surcharge:
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.STAFF,
            is_agent=False,
            is_below_min_margin=False,
        )
    assert app_surcharge.value.status_code == 409

    # QUOTATION_PENDING_APPROVAL -> APPROVED with surcharge required & omitted confirmation -> 409
    with pytest.raises(ConflictError) as app_surcharge_none:
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.MANAGER,
            is_agent=False,
            is_below_min_margin=False,
            requires_manual_surcharge=True,
        )
    assert app_surcharge_none.value.status_code == 409
    assert app_surcharge_none.value.code == "SURCHARGE_NOT_CONFIRMED"

    # ORDERED -> CANCELLED omitting has_erp_synced_po: STAFF -> 403 MANAGER_APPROVAL_REQUIRED
    with pytest.raises(ForbiddenError) as ord_cancel_staff:
        validate_transition(
            CaseStatus.ORDERED,
            CaseStatus.CANCELLED,
            actor_role=UserRole.STAFF,
            is_agent=False,
        )
    assert ord_cancel_staff.value.status_code == 403
    assert ord_cancel_staff.value.code == "MANAGER_APPROVAL_REQUIRED"

    # ORDERED -> CANCELLED omitting has_erp_synced_po: MANAGER -> 409 (must be explicitly evaluated)
    with pytest.raises(InvalidStateTransitionError) as ord_cancel_mgr:
        validate_transition(
            CaseStatus.ORDERED,
            CaseStatus.CANCELLED,
            actor_role=UserRole.MANAGER,
            is_agent=False,
        )
    assert ord_cancel_mgr.value.status_code == 409


def test_clarification_pause_and_resume_to_previous_status() -> None:
    # From RECEIVED -> NEEDS_CLARIFICATION -> RECEIVED
    assert (
        validate_transition(
            CaseStatus.RECEIVED,
            CaseStatus.NEEDS_CLARIFICATION,
            is_agent=False,
        )
        == CaseStatus.NEEDS_CLARIFICATION
    )
    assert get_clarification_resume_status(CaseStatus.RECEIVED) == CaseStatus.RECEIVED
    assert (
        validate_transition(
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.RECEIVED,
            previous_status=CaseStatus.RECEIVED,
            has_pending_clarifications=False,
            is_agent=False,
        )
        == CaseStatus.RECEIVED
    )

    # From WAITING_SUPPLIER_QUOTES -> NEEDS_CLARIFICATION -> WAITING_SUPPLIER_QUOTES
    assert (
        validate_transition(
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            CaseStatus.NEEDS_CLARIFICATION,
            is_agent=False,
        )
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
            is_agent=False,
        )
        == CaseStatus.WAITING_SUPPLIER_QUOTES
    )

    # Cannot resume to wrong status when previous_status was WAITING_SUPPLIER_QUOTES
    with pytest.raises(InvalidStateTransitionError) as wrong_resume:
        validate_transition(
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.RECEIVED,
            previous_status=CaseStatus.WAITING_SUPPLIER_QUOTES,
            has_pending_clarifications=False,
            is_agent=False,
        )
    assert wrong_resume.value.status_code == 409

    # Cannot leave NEEDS_CLARIFICATION while unresolved clarifications exist
    with pytest.raises(InvalidStateTransitionError) as unresolved:
        validate_transition(
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.RECEIVED,
            previous_status=CaseStatus.RECEIVED,
            has_pending_clarifications=True,
            is_agent=False,
        )
    assert unresolved.value.status_code == 409

    # T6: RECEIVED-origin clarification -> WAITING_SUPPLIER_QUOTES when SRFQ created
    assert (
        validate_transition(
            CaseStatus.NEEDS_CLARIFICATION,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            previous_status=CaseStatus.RECEIVED,
            has_pending_clarifications=False,
            allow_clarification_to_srfq=True,
            is_agent=False,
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
                is_agent=False,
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
            is_agent=False,
        )
    assert staff_cancel_err.value.status_code == 403
    assert staff_cancel_err.value.code == "MANAGER_APPROVAL_REQUIRED"

    assert (
        validate_transition(
            CaseStatus.ORDERED,
            CaseStatus.CANCELLED,
            actor_role=UserRole.MANAGER,
            has_erp_synced_po=True,
            is_agent=False,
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
            is_agent=False,
            is_below_min_margin=True,
            requires_manual_surcharge=False,
        )
    assert margin_err.value.status_code == 403
    assert margin_err.value.code == "MANAGER_APPROVAL_REQUIRED"

    assert (
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.MANAGER,
            is_agent=False,
            is_below_min_margin=True,
            requires_manual_surcharge=False,
        )
        == CaseStatus.APPROVED
    )

    # Non-FOB surcharge fails closed when surcharge_confirmed is False/None -> 409
    with pytest.raises(ConflictError) as surcharge_default_err:
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.MANAGER,
            is_agent=False,
            is_below_min_margin=False,
            requires_manual_surcharge=True,
            surcharge_confirmed=False,
        )
    assert surcharge_default_err.value.status_code == 409
    assert surcharge_default_err.value.code == "SURCHARGE_NOT_CONFIRMED"

    # Confirmed manual surcharge -> allowed
    assert (
        validate_transition(
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            CaseStatus.APPROVED,
            actor_role=UserRole.STAFF,
            is_agent=False,
            is_below_min_margin=False,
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


def test_is_agent_is_required_keyword_only_argument(db_session: Session) -> None:
    """Calling validate_transition or validate_case_transition without is_agent raises TypeError."""
    with pytest.raises(TypeError):
        validate_transition(  # type: ignore[call-arg]
            CaseStatus.RECEIVED,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            has_pending_clarifications=False,
        )

    case = RfqCase(case_no="CASE-2026-990", status=CaseStatus.RECEIVED)
    db_session.add(case)
    db_session.commit()

    with pytest.raises(TypeError):
        validate_case_transition(  # type: ignore[call-arg]
            db_session,
            case,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
        )


def test_human_only_transitions_require_valid_actor_role(db_session: Session) -> None:
    """Human-only target states must reject actor_role=None and non-UserRole values with 403."""
    valid_source_by_target: dict[CaseStatus, CaseStatus] = {
        CaseStatus.APPROVED: CaseStatus.QUOTATION_PENDING_APPROVAL,
        CaseStatus.ORDERED: CaseStatus.APPROVED,
        CaseStatus.INVOICED: CaseStatus.ORDERED,
        CaseStatus.CANCELLED: CaseStatus.RECEIVED,
    }
    assert set(valid_source_by_target.keys()) == set(HUMAN_ONLY_TARGET_STATES)

    for target_status in HUMAN_ONLY_TARGET_STATES:
        source_status = valid_source_by_target[target_status]
        with pytest.raises(ForbiddenError) as none_err:
            validate_transition(
                source_status,
                target_status,
                is_agent=False,
                actor_role=None,
                is_below_min_margin=False,
                requires_manual_surcharge=False,
                has_erp_synced_po=False,
            )
        assert none_err.value.status_code == 403
        assert none_err.value.code == "FORBIDDEN"

        for bad_role in ("STAFF", "MANAGER", "ADMIN", 123):
            invalid_role: Any = bad_role
            with pytest.raises(ForbiddenError) as bad_err:
                validate_transition(
                    source_status,
                    target_status,
                    is_agent=False,
                    actor_role=invalid_role,
                    is_below_min_margin=False,
                    requires_manual_surcharge=False,
                    has_erp_synced_po=False,
                )
            assert bad_err.value.status_code == 403
            assert bad_err.value.code == "FORBIDDEN"

    # Also verify DB-backed validate_case_transition enforces actor_role=None -> 403
    case = RfqCase(case_no="CASE-2026-991", status=CaseStatus.APPROVED)
    db_session.add(case)
    db_session.commit()

    with pytest.raises(ForbiddenError) as db_err:
        validate_case_transition(
            db_session,
            case,
            CaseStatus.ORDERED,
            is_agent=False,
            actor_role=None,
        )
    assert db_err.value.status_code == 403
    assert db_err.value.code == "FORBIDDEN"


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
        validate_transition(
            from_status,
            to_status,
            actor_role=UserRole.MANAGER,
            is_agent=False,
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "INVALID_STATE_TRANSITION"


# ---------------------------------------------------------------------------
# DB-backed validate_case_transition() tests
# ---------------------------------------------------------------------------


def _make_quotation(
    *,
    case_id: int,
    quotation_no: str,
    version: int = 1,
    status: str = "PENDING_APPROVAL",
    is_below_min_margin: bool = False,
    requires_manual_surcharge: bool = False,
    surcharge_confirmed: bool = False,
) -> Quotation:
    return Quotation(
        quotation_no=quotation_no,
        case_id=case_id,
        version=version,
        status=status,
        currency="USD",
        incoterms="CIF Rotterdam" if requires_manual_surcharge else "FOB Busan",
        port_of_loading="Busan, Republic of Korea",
        valid_until=date(2027, 1, 31),
        applied_markup_rate=Decimal("10.00") if is_below_min_margin else Decimal("25.00"),
        total_cost=Decimal("1000.00"),
        total_sell=Decimal("1100.00") if is_below_min_margin else Decimal("1250.00"),
        surcharge_amount=Decimal("0.00"),
        grand_total=Decimal("1100.00") if is_below_min_margin else Decimal("1250.00"),
        gross_profit=Decimal("100.00") if is_below_min_margin else Decimal("250.00"),
        gross_margin_rate=Decimal("9.09") if is_below_min_margin else Decimal("20.00"),
        min_gross_margin_threshold=Decimal("15.00"),
        is_below_min_margin=is_below_min_margin,
        requires_manual_surcharge=requires_manual_surcharge,
        surcharge_confirmed=surcharge_confirmed,
    )


def test_validate_case_transition_clarifications_and_stock_shortcut(db_session: Session) -> None:
    case = RfqCase(case_no="CASE-2026-901", status=CaseStatus.RECEIVED)
    db_session.add(case)
    db_session.flush()

    # Empty items -> stock shortcut fails closed (409)
    with pytest.raises(InvalidStateTransitionError):
        validate_case_transition(
            db_session,
            case,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            is_agent=False,
        )

    # All items INVENTORY -> stock shortcut succeeds
    item1 = RfqCaseItem(
        case_id=case.id,
        line_no=1,
        raw_product_name="Shaft Seal Gasket SG-300",
        raw_part_number="SG-300",
        quantity=5,
        fulfillment_source="INVENTORY",
    )
    db_session.add(item1)
    db_session.commit()

    assert (
        validate_case_transition(
            db_session,
            case,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            is_agent=False,
        )
        == CaseStatus.QUOTATION_PENDING_APPROVAL
    )

    # Open PENDING clarification blocks BOTH RECEIVED -> WAITING_SUPPLIER_QUOTES and shortcut (409)
    clar = PendingClarification(
        case_id=case.id,
        clarification_type="PRODUCT_MISMATCH",
        question_text="Confirm part number HP200A",
        status="PENDING",
    )
    db_session.add(clar)
    db_session.commit()

    with pytest.raises(InvalidStateTransitionError) as exc_open:
        validate_case_transition(
            db_session,
            case,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            is_agent=False,
        )
    assert exc_open.value.status_code == 409

    # Pause to NEEDS_CLARIFICATION -> blocked from resuming while PENDING
    case.previous_status = CaseStatus.RECEIVED
    case.status = CaseStatus.NEEDS_CLARIFICATION
    db_session.add(case)
    db_session.commit()

    with pytest.raises(InvalidStateTransitionError) as exc_resume_blocked:
        validate_case_transition(
            db_session,
            case,
            CaseStatus.RECEIVED,
            is_agent=False,
        )
    assert exc_resume_blocked.value.status_code == 409

    # Resolve clarification -> resume to RECEIVED succeeds
    clar.status = "RESOLVED"
    db_session.add(clar)
    db_session.commit()

    assert (
        validate_case_transition(
            db_session,
            case,
            CaseStatus.RECEIVED,
            is_agent=False,
        )
        == CaseStatus.RECEIVED
    )

    # Mixed PROCUREMENT + INVENTORY -> shortcut blocked (409)
    case.status = CaseStatus.RECEIVED
    db_session.add(
        RfqCaseItem(
            case_id=case.id,
            line_no=2,
            raw_product_name="Hydraulic Pump HP-200",
            raw_part_number="HP-200",
            quantity=10,
            fulfillment_source="PROCUREMENT",
        )
    )
    db_session.commit()

    with pytest.raises(InvalidStateTransitionError):
        validate_case_transition(
            db_session,
            case,
            CaseStatus.QUOTATION_PENDING_APPROVAL,
            is_agent=False,
        )
    assert (
        validate_case_transition(
            db_session,
            case,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            is_agent=False,
        )
        == CaseStatus.WAITING_SUPPLIER_QUOTES
    )


def test_validate_case_transition_low_margin_surcharge_and_erp_synced_po(
    db_session: Session,
) -> None:
    staff = db_session.query(User).filter(User.email == "staff@tradeflow.local").one()

    case = RfqCase(
        case_no="CASE-2026-902",
        status=CaseStatus.QUOTATION_PENDING_APPROVAL,
        incoterms="CIF Rotterdam",
        requires_manual_surcharge=True,
        surcharge_confirmed=False,
    )
    db_session.add(case)
    db_session.commit()

    # No pending quotation in DB -> fails closed (409)
    with pytest.raises(InvalidStateTransitionError) as no_quo_err:
        validate_case_transition(
            db_session,
            case,
            CaseStatus.APPROVED,
            actor_role=UserRole.MANAGER,
            is_agent=False,
        )
    assert no_quo_err.value.status_code == 409

    # Pending quotation with low margin & unconfirmed CIF surcharge -> 409 SURCHARGE_NOT_CONFIRMED
    low_margin_quo = _make_quotation(
        case_id=case.id,
        quotation_no="QUO-2026-901",
        version=1,
        is_below_min_margin=True,
        requires_manual_surcharge=True,
        surcharge_confirmed=False,
    )
    db_session.add(low_margin_quo)
    db_session.commit()

    with pytest.raises(ConflictError) as cif_err:
        validate_case_transition(
            db_session,
            case,
            CaseStatus.APPROVED,
            actor_role=UserRole.MANAGER,
            is_agent=False,
        )
    assert cif_err.value.status_code == 409
    assert cif_err.value.code == "SURCHARGE_NOT_CONFIRMED"

    # Confirm surcharge on BOTH case & quotation -> STAFF blocked by low margin (403), MANAGER OK
    case.surcharge_confirmed = True
    low_margin_quo.surcharge_confirmed = True
    db_session.add_all([case, low_margin_quo])
    db_session.commit()

    with pytest.raises(ForbiddenError) as staff_margin_err:
        validate_case_transition(
            db_session,
            case,
            CaseStatus.APPROVED,
            actor_role=UserRole.STAFF,
            is_agent=False,
        )
    assert staff_margin_err.value.status_code == 403
    assert staff_margin_err.value.code == "MANAGER_APPROVAL_REQUIRED"

    assert (
        validate_case_transition(
            db_session,
            case,
            CaseStatus.APPROVED,
            actor_role=UserRole.MANAGER,
            is_agent=False,
        )
        == CaseStatus.APPROVED
    )

    # Normal-margin quotation v2 -> STAFF allowed when selected (latest or explicit quotation_id)
    normal_quo = _make_quotation(
        case_id=case.id,
        quotation_no="QUO-2026-902",
        version=2,
        is_below_min_margin=False,
        requires_manual_surcharge=True,
        surcharge_confirmed=True,
    )
    db_session.add(normal_quo)
    db_session.commit()

    assert (
        validate_case_transition(
            db_session,
            case,
            CaseStatus.APPROVED,
            actor_role=UserRole.STAFF,
            is_agent=False,
            quotation_id=normal_quo.id,
        )
        == CaseStatus.APPROVED
    )
    # Explicit old low-margin quotation_id still enforces MANAGER
    with pytest.raises(ForbiddenError):
        validate_case_transition(
            db_session,
            case,
            CaseStatus.APPROVED,
            actor_role=UserRole.STAFF,
            is_agent=False,
            quotation_id=low_margin_quo.id,
        )

    # ORDERED + ERP_SYNCED PO -> STAFF cancel blocked (403), MANAGER allowed
    case.status = CaseStatus.ORDERED
    po = PurchaseOrder(
        po_no="PO-2026-901",
        case_id=case.id,
        quotation_id=normal_quo.id,
        erp_supplier_id=1,
        erp_supplier_code="SUP-001",
        supplier_name="Demo Parts Supplier",
        currency="USD",
        total_amount=Decimal("1000.00"),
        status="CREATED",
        created_by=staff.id,
    )
    db_session.add_all([case, po])
    db_session.commit()

    # Before ERP sync (status=CREATED), STAFF can cancel
    assert (
        validate_case_transition(
            db_session,
            case,
            CaseStatus.CANCELLED,
            actor_role=UserRole.STAFF,
            is_agent=False,
        )
        == CaseStatus.CANCELLED
    )

    # Once ERP_SYNCED, STAFF gets 403 MANAGER_APPROVAL_REQUIRED, MANAGER succeeds
    po.status = "ERP_SYNCED"
    db_session.add(po)
    db_session.commit()

    with pytest.raises(ForbiddenError) as staff_po_cancel:
        validate_case_transition(
            db_session,
            case,
            CaseStatus.CANCELLED,
            actor_role=UserRole.STAFF,
            is_agent=False,
        )
    assert staff_po_cancel.value.status_code == 403
    assert staff_po_cancel.value.code == "MANAGER_APPROVAL_REQUIRED"

    assert (
        validate_case_transition(
            db_session,
            case,
            CaseStatus.CANCELLED,
            actor_role=UserRole.MANAGER,
            is_agent=False,
        )
        == CaseStatus.CANCELLED
    )
