"""Dashboard KPI summary, monthly trends, and AI Agent performance analytics router."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db import get_db
from app.models.agent import AgentRun, AgentToolCall, PendingClarification
from app.models.cases import RfqCase, RfqCaseItem
from app.models.enums import CaseStatus
from app.models.master import Customer, User
from app.models.operations import AutomationJob
from app.models.trade_docs import Quotation
from app.schemas.analytics import (
    AgentPerformanceResponse,
    AgentToolStatItem,
    AnalyticsCaseActivityItem,
    AnalyticsSummaryResponse,
    ClarificationBreakdownItem,
    MonthlyTrendItem,
    MonthlyTrendsResponse,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])

DECIMAL_2 = Decimal("0.01")
ZERO = Decimal("0.00")
HUNDRED = Decimal("100.00")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(DECIMAL_2, rounding=ROUND_HALF_UP)


def _fmt_dec2(value: Decimal) -> str:
    return f"{_q2(value):.2f}"


def _calc_percent(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "0.00"
    pct = (Decimal(numerator) / Decimal(denominator)) * HUNDRED
    return _fmt_dec2(pct)


def _utc_timestamp(dt: datetime | None) -> float:
    if dt is None:
        return 0.0
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).timestamp()
    return dt.astimezone(UTC).timestamp()


def _month_key(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC)
    return f"{dt.year:04d}-{dt.month:02d}"


def _generate_month_buckets(months: int, *, reference_now: datetime | None = None) -> list[str]:
    now = reference_now or datetime.now(UTC)
    total_months = now.year * 12 + (now.month - 1)
    buckets: list[str] = []
    for offset in range(months - 1, -1, -1):
        year, month_zero_idx = divmod(total_months - offset, 12)
        buckets.append(f"{year:04d}-{month_zero_idx + 1:02d}")
    return buckets


def _build_case_activity_items(
    db: Session,
    cases: list[RfqCase],
) -> list[AnalyticsCaseActivityItem]:
    if not cases:
        return []

    customer_ids = {c.customer_id for c in cases if c.customer_id is not None}
    customer_name_map: dict[int, str] = {}
    if customer_ids:
        for cid, cname in db.execute(
            select(Customer.id, Customer.company_name).where(Customer.id.in_(customer_ids))
        ).all():
            customer_name_map[int(cid)] = str(cname)

    case_ids = [c.id for c in cases]
    items_by_case: dict[int, list[RfqCaseItem]] = defaultdict(list)
    for item in db.execute(
        select(RfqCaseItem)
        .where(RfqCaseItem.case_id.in_(case_ids))
        .order_by(RfqCaseItem.case_id.asc(), RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
    ).scalars():
        items_by_case[item.case_id].append(item)

    result: list[AnalyticsCaseActivityItem] = []
    for case in cases:
        customer_name = (
            customer_name_map.get(case.customer_id)
            if case.customer_id is not None
            else None
        ) or case.raw_customer_name

        case_items = items_by_case.get(case.id, [])
        items_summary: str | None = None
        if case_items:
            first_item = case_items[0]
            first_label = (first_item.raw_part_number or first_item.raw_product_name or "").strip()
            if first_label:
                if len(case_items) > 1:
                    items_summary = f"{first_label} 외 {len(case_items) - 1}건"
                else:
                    items_summary = first_label

        if customer_name and items_summary:
            title = f"{customer_name} — {items_summary}"
        elif customer_name:
            title = customer_name
        elif items_summary:
            title = items_summary
        else:
            title = case.case_no

        result.append(
            AnalyticsCaseActivityItem(
                case_id=case.id,
                case_no=case.case_no,
                title=title,
                customer_name=customer_name,
                case_status=case.status.value,
                updated_at=case.updated_at,
            )
        )
    return result


def _latest_quotations_per_case(
    quotations: list[Quotation],
) -> tuple[dict[int, Quotation], dict[int, Quotation], dict[int, Quotation]]:
    """Compute per-case latest APPROVED, latest non-SUPERSEDED, and latest active/approved quotes.

    Input quotations are sorted by `(version DESC, id DESC)` so the first seen per case wins.
    """
    ordered = sorted(quotations, key=lambda q: (q.version, q.id), reverse=True)
    latest_approved: dict[int, Quotation] = {}
    latest_non_superseded: dict[int, Quotation] = {}
    latest_active_or_approved: dict[int, Quotation] = {}

    for q in ordered:
        if q.status == "APPROVED" and q.case_id not in latest_approved:
            latest_approved[q.case_id] = q
        if q.status != "SUPERSEDED" and q.case_id not in latest_non_superseded:
            latest_non_superseded[q.case_id] = q
        if (
            q.status in ("DRAFT", "PENDING_APPROVAL", "APPROVED")
            and q.case_id not in latest_active_or_approved
        ):
            latest_active_or_approved[q.case_id] = q

    return latest_approved, latest_non_superseded, latest_active_or_approved


@router.get("/summary", response_model=AnalyticsSummaryResponse)
def get_analytics_summary(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnalyticsSummaryResponse:
    """Return all-time dashboard KPIs with deterministic Decimal arithmetic."""
    all_cases = list(db.execute(select(RfqCase)).scalars())
    new_rfq_count = len(all_cases)

    pending_approval_count = 0
    needs_clarification_count = 0
    waiting_supplier_quotes_count = 0
    won_case_ids: set[int] = set()
    cancelled_count = 0

    for case in all_cases:
        if case.status == CaseStatus.QUOTATION_PENDING_APPROVAL:
            pending_approval_count += 1
        elif case.status == CaseStatus.NEEDS_CLARIFICATION:
            needs_clarification_count += 1
        elif case.status == CaseStatus.WAITING_SUPPLIER_QUOTES:
            waiting_supplier_quotes_count += 1
        elif case.status in (CaseStatus.ORDERED, CaseStatus.INVOICED):
            won_case_ids.add(case.id)
        elif case.status == CaseStatus.CANCELLED:
            cancelled_count += 1

    agent_auto_count = int(
        db.execute(
            select(func.count(AgentRun.id)).where(
                AgentRun.run_status.in_(("COMPLETED", "PAUSED"))
            )
        ).scalar_one()
    )
    automation_auto_count = int(
        db.execute(
            select(func.count(AutomationJob.id)).where(AutomationJob.status == "SUCCEEDED")
        ).scalar_one()
    )
    auto_processed_count = agent_auto_count + automation_auto_count

    all_quotations = list(db.execute(select(Quotation)).scalars())
    latest_approved, latest_non_superseded, latest_active_or_approved = (
        _latest_quotations_per_case(all_quotations)
    )

    ordered_or_invoiced_amount = ZERO
    for cid in won_case_ids:
        approved_q = latest_approved.get(cid)
        if approved_q is not None:
            ordered_or_invoiced_amount += Decimal(approved_q.grand_total)

    quoted_total_amount = ZERO
    for q in latest_non_superseded.values():
        quoted_total_amount += Decimal(q.grand_total)

    win_rate_percent = _calc_percent(len(won_case_ids), len(won_case_ids) + cancelled_count)

    margin_quotes = list(latest_active_or_approved.values())
    if margin_quotes:
        total_margin = sum((Decimal(q.gross_margin_rate) for q in margin_quotes), ZERO)
        avg_gross_margin_rate = _fmt_dec2(total_margin / Decimal(len(margin_quotes)))
    else:
        avg_gross_margin_rate = "0.00"

    recent_cases = sorted(
        all_cases,
        key=lambda c: (_utc_timestamp(c.updated_at), c.id),
        reverse=True,
    )[:5]

    action_candidates = [
        c
        for c in all_cases
        if c.status in (CaseStatus.NEEDS_CLARIFICATION, CaseStatus.QUOTATION_PENDING_APPROVAL)
    ]
    action_candidates.sort(
        key=lambda c: (
            0 if c.status == CaseStatus.NEEDS_CLARIFICATION else 1,
            -_utc_timestamp(c.updated_at),
            -c.id,
        )
    )
    action_cases = action_candidates[:8]

    return AnalyticsSummaryResponse(
        period="ALL_TIME",
        new_rfq_count=new_rfq_count,
        pending_approval_count=pending_approval_count,
        needs_clarification_count=needs_clarification_count,
        waiting_supplier_quotes_count=waiting_supplier_quotes_count,
        auto_processed_count=auto_processed_count,
        ordered_or_invoiced_amount=_fmt_dec2(ordered_or_invoiced_amount),
        quoted_total_amount=_fmt_dec2(quoted_total_amount),
        win_rate_percent=win_rate_percent,
        avg_gross_margin_rate=avg_gross_margin_rate,
        recent_activities=_build_case_activity_items(db, recent_cases),
        action_required_cases=_build_case_activity_items(db, action_cases),
    )


@router.get("/monthly-trends", response_model=MonthlyTrendsResponse)
def get_monthly_trends(
    months: int = Query(6, ge=1, le=24),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MonthlyTrendsResponse:
    """Return chronological YYYY-MM quotation/order/cancellation trends with zero-filled buckets."""
    bucket_keys = _generate_month_buckets(months)
    buckets: dict[str, dict[str, int | Decimal]] = {
        key: {
            "quoted_count": 0,
            "quoted_amount": ZERO,
            "ordered_count": 0,
            "ordered_amount": ZERO,
            "cancelled_count": 0,
        }
        for key in bucket_keys
    }

    all_cases = list(db.execute(select(RfqCase)).scalars())
    all_quotations = list(db.execute(select(Quotation)).scalars())
    latest_approved, latest_non_superseded, _ = _latest_quotations_per_case(all_quotations)

    for q in latest_non_superseded.values():
        m_key = _month_key(q.created_at)
        if m_key in buckets:
            buckets[m_key]["quoted_count"] = int(buckets[m_key]["quoted_count"]) + 1
            buckets[m_key]["quoted_amount"] = (
                Decimal(buckets[m_key]["quoted_amount"]) + Decimal(q.grand_total)
            )

    for case in all_cases:
        if case.status in (CaseStatus.ORDERED, CaseStatus.INVOICED):
            m_key = _month_key(case.ordered_at or case.updated_at or case.created_at)
            if m_key in buckets:
                buckets[m_key]["ordered_count"] = int(buckets[m_key]["ordered_count"]) + 1
                approved_q = latest_approved.get(case.id)
                if approved_q is not None:
                    buckets[m_key]["ordered_amount"] = (
                        Decimal(buckets[m_key]["ordered_amount"])
                        + Decimal(approved_q.grand_total)
                    )
        elif case.status == CaseStatus.CANCELLED:
            m_key = _month_key(case.cancelled_at or case.updated_at or case.created_at)
            if m_key in buckets:
                buckets[m_key]["cancelled_count"] = int(buckets[m_key]["cancelled_count"]) + 1

    items: list[MonthlyTrendItem] = []
    for key in bucket_keys:
        b = buckets[key]
        ordered_cnt = int(b["ordered_count"])
        cancelled_cnt = int(b["cancelled_count"])
        items.append(
            MonthlyTrendItem(
                month=key,
                quoted_count=int(b["quoted_count"]),
                quoted_amount=_fmt_dec2(Decimal(b["quoted_amount"])),
                ordered_count=ordered_cnt,
                ordered_amount=_fmt_dec2(Decimal(b["ordered_amount"])),
                cancelled_count=cancelled_cnt,
                win_rate_percent=_calc_percent(ordered_cnt, ordered_cnt + cancelled_cnt),
            )
        )

    return MonthlyTrendsResponse(months=months, items=items)


@router.get("/agent-performance", response_model=AgentPerformanceResponse)
def get_agent_performance(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AgentPerformanceResponse:
    """Return AI Agent run counts, clarification breakdown, and per-tool execution stats."""
    runs = list(db.execute(select(AgentRun)).scalars())
    total_runs = len(runs)
    completed_runs = sum(1 for r in runs if r.run_status == "COMPLETED")
    paused_runs = sum(1 for r in runs if r.run_status == "PAUSED")
    failed_runs = sum(1 for r in runs if r.run_status == "FAILED")

    if total_runs > 0:
        total_steps = sum(int(r.step_count or 0) for r in runs)
        avg_steps_per_run = float(_q2(Decimal(total_steps) / Decimal(total_runs)))
    else:
        avg_steps_per_run = 0.0

    clar_rows = db.execute(
        select(
            PendingClarification.clarification_type,
            func.count(PendingClarification.id),
        ).group_by(PendingClarification.clarification_type)
    ).all()
    clarification_breakdown = sorted(
        [
            ClarificationBreakdownItem(
                clarification_type=str(clar_type),
                count=int(cnt),
            )
            for clar_type, cnt in clar_rows
        ],
        key=lambda item: (-item.count, item.clarification_type),
    )

    tool_calls = list(db.execute(select(AgentToolCall)).scalars())
    grouped_tools: dict[str, dict[str, int]] = {}
    for tc in tool_calls:
        bucket = grouped_tools.setdefault(
            tc.tool_name,
            {
                "total": 0,
                "success": 0,
                "failed": 0,
                "blocked": 0,
                "duration_sum": 0,
                "duration_count": 0,
            },
        )
        bucket["total"] += 1
        if tc.status == "SUCCESS":
            bucket["success"] += 1
        elif tc.status == "FAILED":
            bucket["failed"] += 1
        elif tc.status == "BLOCKED":
            bucket["blocked"] += 1
        if tc.duration_ms is not None:
            bucket["duration_sum"] += int(tc.duration_ms)
            bucket["duration_count"] += 1

    tool_stats = [
        AgentToolStatItem(
            tool_name=tool_name,
            total_calls=stats["total"],
            success_calls=stats["success"],
            failed_calls=stats["failed"],
            blocked_calls=stats["blocked"],
            success_rate_percent=_calc_percent(stats["success"], stats["total"]),
            avg_duration_ms=(
                float(_q2(Decimal(stats["duration_sum"]) / Decimal(stats["duration_count"])))
                if stats["duration_count"] > 0
                else 0.0
            ),
        )
        for tool_name, stats in sorted(
            grouped_tools.items(),
            key=lambda kv: (-kv[1]["total"], kv[0]),
        )
    ]

    return AgentPerformanceResponse(
        total_runs=total_runs,
        completed_runs=completed_runs,
        paused_runs=paused_runs,
        failed_runs=failed_runs,
        avg_steps_per_run=avg_steps_per_run,
        clarification_breakdown=clarification_breakdown,
        tool_stats=tool_stats,
    )
