"""Pydantic v2 schemas for Dashboard KPI & Agent Performance Analytics (/api/v1/analytics)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class AnalyticsCaseActivityItem(BaseModel):
    """Compact RFQ case activity/action-required summary row."""

    case_id: int
    case_no: str
    title: str
    customer_name: str | None = None
    case_status: str
    updated_at: datetime


class AnalyticsSummaryResponse(BaseModel):
    """Dashboard KPI summary with deterministic Decimal string money/rate metrics."""

    period: str = "ALL_TIME"
    new_rfq_count: int
    pending_approval_count: int
    needs_clarification_count: int
    waiting_supplier_quotes_count: int
    auto_processed_count: int
    ordered_or_invoiced_amount: str
    quoted_total_amount: str
    win_rate_percent: str
    avg_gross_margin_rate: str
    recent_activities: list[AnalyticsCaseActivityItem] = Field(default_factory=list)
    action_required_cases: list[AnalyticsCaseActivityItem] = Field(default_factory=list)


class MonthlyTrendItem(BaseModel):
    """Single calendar month bucket (YYYY-MM) for quotation/order/win-rate trends."""

    month: str
    quoted_count: int
    quoted_amount: str
    ordered_count: int
    ordered_amount: str
    cancelled_count: int
    win_rate_percent: str


class MonthlyTrendsResponse(BaseModel):
    """Chronological monthly trade KPI trend series."""

    months: int
    items: list[MonthlyTrendItem]


class ClarificationBreakdownItem(BaseModel):
    """Distribution count per human-in-the-loop clarification type."""

    clarification_type: str
    count: int


class AgentToolStatItem(BaseModel):
    """Per-tool execution counts, success rate percentage, and average duration."""

    tool_name: str
    total_calls: int
    success_calls: int
    failed_calls: int
    blocked_calls: int
    success_rate_percent: str
    avg_duration_ms: float


class AgentPerformanceResponse(BaseModel):
    """Aggregated AI Agent run statistics, clarification breakdown, and tool metrics."""

    total_runs: int
    completed_runs: int
    paused_runs: int
    failed_runs: int
    avg_steps_per_run: float
    clarification_breakdown: list[ClarificationBreakdownItem] = Field(default_factory=list)
    tool_stats: list[AgentToolStatItem] = Field(default_factory=list)
