"""AI Agent execution, tool call audit, clarifications, and email draft ORM models."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.cases import CASE_STATUS_ENUM
from app.models.enums import ALLOWED_AGENT_TOOLS, CaseStatus

BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")
JSONB_COMPAT = JSONB().with_variant(JSON(), "sqlite")

_ALLOWED_TOOLS_SQL = ", ".join(f"'{tool}'" for tool in ALLOWED_AGENT_TOOLS)


class AgentRun(Base):
    """AI Agent DB-state-driven execution run."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(
            "trigger_source IN ('USER_CHAT', 'DOCUMENT_UPLOAD', 'CLARIFICATION_RESUME', "
            "'SUPPLIER_QUOTE_UPLOAD', 'FOLDER_AUTOMATION')",
            name="agent_runs_trigger_source_check",
        ),
        CheckConstraint(
            "run_status IN ('RUNNING', 'PAUSED', 'COMPLETED', 'FAILED')",
            name="agent_runs_run_status_check",
        ),
        CheckConstraint(
            "stop_reason IS NULL OR stop_reason IN ("
            "'NEEDS_CLARIFICATION', 'WAITING_SUPPLIER_QUOTES', "
            "'QUOTATION_CREATED', 'MAX_STEPS_REACHED', 'COMPLETED', 'ERROR')",
            name="agent_runs_stop_reason_check",
        ),
        Index("idx_agent_runs_case_id", "case_id", desc("started_at")),
        Index("idx_agent_runs_status", "run_status"),
        Index("idx_agent_runs_resumed_from", "resumed_from_run_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    case_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id", ondelete="CASCADE"),
        nullable=True,
    )
    resumed_from_run_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    triggered_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    trigger_source: Mapped[str] = mapped_column(String(30), nullable=False)
    user_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_case_status: Mapped[CaseStatus | None] = mapped_column(CASE_STATUS_ENUM, nullable=True)
    end_case_status: Mapped[CaseStatus | None] = mapped_column(CASE_STATUS_ENUM, nullable=True)
    run_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="RUNNING",
        server_default=text("'RUNNING'"),
    )
    stop_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    summary_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    step_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    llm_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    total_tokens: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tool_calls: Mapped[list["AgentToolCall"]] = relationship(
        "AgentToolCall",
        back_populates="agent_run",
        cascade="all, delete-orphan",
    )


class AgentToolCall(Base):
    """AI Agent tool call audit log enforcing the 12-tool allowlist while allowing BLOCKED logs."""

    __tablename__ = "agent_tool_calls"
    __table_args__ = (
        CheckConstraint("step_no >= 1", name="agent_tool_calls_step_no_min"),
        CheckConstraint(
            "status IN ('SUCCESS', 'FAILED', 'BLOCKED')",
            name="agent_tool_calls_status_check",
        ),
        CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name="agent_tool_calls_duration_non_negative",
        ),
        CheckConstraint(
            f"status = 'BLOCKED' OR tool_name IN ({_ALLOWED_TOOLS_SQL})",
            name="agent_tool_calls_allowlist_check",
        ),
        Index("idx_agent_tool_calls_run_id", "agent_run_id", "step_no"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    agent_run_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("agent_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    step_no: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    input_args_json: Mapped[dict[str, object]] = mapped_column(JSONB_COMPAT, nullable=False)
    output_result_json: Mapped[dict[str, object] | None] = mapped_column(
        JSONB_COMPAT,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    agent_run: Mapped["AgentRun"] = relationship("AgentRun", back_populates="tool_calls")


class PendingClarification(Base):
    """Human-in-the-loop clarification request queue."""

    __tablename__ = "pending_clarifications"
    __table_args__ = (
        CheckConstraint(
            "clarification_type IN ("
            "'NEW_CUSTOMER', 'PRODUCT_MISMATCH', 'UNREGISTERED_PRICE_OR_SUPPLIER', "
            "'ORIGIN_MISMATCH', 'INCOTERMS_SURCHARGE', 'OCR_UNCERTAIN', 'OTHER')",
            name="pending_clarifications_type_check",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'RESOLVED', 'DISMISSED')",
            name="pending_clarifications_status_check",
        ),
        Index("idx_pending_clarifications_case_status", "case_id", "status"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id", ondelete="CASCADE"),
        nullable=False,
    )
    agent_run_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    clarification_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_case_item_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("rfq_case_items.id", ondelete="CASCADE"),
        nullable=True,
    )
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    options_json: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB_COMPAT,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        server_default=text("'PENDING'"),
    )
    response_json: Mapped[dict[str, object] | None] = mapped_column(JSONB_COMPAT, nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class EmailDraft(Base):
    """English email drafts generated for review (external sending excluded)."""

    __tablename__ = "email_drafts"
    __table_args__ = (
        CheckConstraint(
            "draft_type IN ('SUPPLIER_RFQ', 'SUPPLIER_REMINDER', "
            "'CUSTOMER_QUOTATION_REPLY', 'CLARIFICATION_REQUEST')",
            name="email_drafts_draft_type_check",
        ),
        Index("idx_email_drafts_case_created", "case_id", desc("created_at")),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id", ondelete="CASCADE"),
        nullable=False,
    )
    draft_type: Mapped[str] = mapped_column(String(32), nullable=False)
    recipient_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    recipient_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_agent_run_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
