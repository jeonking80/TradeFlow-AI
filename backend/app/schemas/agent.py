"""Pydantic v2 strict schemas for AI Agent runs, tool audit logs, and 12 allowlisted tool inputs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AgentTriggerSourceLiteral = Literal[
    "USER_CHAT",
    "DOCUMENT_UPLOAD",
    "CLARIFICATION_RESUME",
    "SUPPLIER_QUOTE_UPLOAD",
    "FOLDER_AUTOMATION",
]

AgentResumeTriggerSourceLiteral = Literal[
    "CLARIFICATION_RESUME",
    "SUPPLIER_QUOTE_UPLOAD",
    "USER_CHAT",
]

AgentRunStatusLiteral = Literal["RUNNING", "PAUSED", "COMPLETED", "FAILED"]
ToolCallStatusLiteral = Literal["SUCCESS", "FAILED", "BLOCKED"]

ClarificationTypeLiteral = Literal[
    "NEW_CUSTOMER",
    "PRODUCT_MISMATCH",
    "UNREGISTERED_PRICE_OR_SUPPLIER",
    "ORIGIN_MISMATCH",
    "INCOTERMS_SURCHARGE",
    "OCR_UNCERTAIN",
    "OTHER",
]

DraftEmailTypeLiteral = Literal[
    "SUPPLIER_RFQ",
    "SUPPLIER_REMINDER",
    "CUSTOMER_QUOTATION_REPLY",
    "CLARIFICATION_REQUEST",
]


# ---------------------------------------------------------------------------
# REST API Request & Response Schemas
# ---------------------------------------------------------------------------


class AgentRunCreateRequest(BaseModel):
    """Request body for POST /api/v1/agent/runs."""

    model_config = ConfigDict(extra="forbid")

    case_id: int | None = Field(default=None, ge=1)
    user_prompt: str | None = Field(default=None, max_length=4000)
    trigger_source: AgentTriggerSourceLiteral = "USER_CHAT"

    @field_validator("user_prompt")
    @classmethod
    def _normalize_prompt(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    @model_validator(mode="after")
    def _require_case_or_prompt(self) -> AgentRunCreateRequest:
        if self.case_id is None and not self.user_prompt:
            raise ValueError("At least one of 'case_id' or a non-blank 'user_prompt' is required.")
        return self


class AgentRunResumeRequest(BaseModel):
    """Request body for POST /api/v1/agent/runs/{agent_run_id}/resume."""

    model_config = ConfigDict(extra="forbid")

    user_prompt: str | None = Field(default=None, max_length=4000)
    trigger_source: AgentResumeTriggerSourceLiteral = "CLARIFICATION_RESUME"

    @field_validator("user_prompt")
    @classmethod
    def _normalize_prompt(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None


class AgentToolCallResponse(BaseModel):
    """Single step audit record from agent_tool_calls."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    step_no: int
    tool_name: str
    input_args_json: dict[str, Any]
    output_result_json: dict[str, Any] | None
    status: ToolCallStatusLiteral
    error_message: str | None
    duration_ms: int | None
    created_at: datetime


class PendingClarificationSummary(BaseModel):
    """Summary of a pending or recently created clarification linked to an agent run."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    case_id: int
    agent_run_id: int | None
    clarification_type: str
    target_case_item_id: int | None
    question_text: str
    options_json: list[dict[str, Any]]
    status: str
    response_json: dict[str, Any] | None
    created_at: datetime


class AgentRunResponse(BaseModel):
    """Canonical response for POST/GET /api/v1/agent/runs endpoints."""

    id: int
    agent_run_id: int
    resumed_from_run_id: int | None
    case_id: int | None
    trigger_source: str
    user_prompt: str | None
    run_status: str
    stop_reason: str | None
    case_status_before: str | None
    case_status_after: str | None
    start_case_status: str | None
    end_case_status: str | None
    assistant_summary: str | None
    summary_message: str | None
    error_message: str | None
    step_count: int
    llm_model: str | None
    total_tokens: int
    started_at: datetime
    finished_at: datetime | None
    pending_clarification: PendingClarificationSummary | None = None
    tool_calls: list[AgentToolCallResponse] = Field(default_factory=list)


class AgentRunListResponse(BaseModel):
    """Paginated response for GET /api/v1/agent/runs."""

    items: list[AgentRunResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


# ---------------------------------------------------------------------------
# Strict Input Schemas for the Exact 12 Allowlisted Agent Tools (extra="forbid")
# ---------------------------------------------------------------------------


class AnalyzeDocumentToolArgs(BaseModel):
    """Tool 1: analyze_document input schema."""

    model_config = ConfigDict(extra="forbid")

    document_id: int = Field(ge=1, description="Uploaded document ID to inspect or extract.")


class SearchCustomerToolArgs(BaseModel):
    """Tool 2: search_customer input schema."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=200, description="Customer company name keyword.")

    @field_validator("query")
    @classmethod
    def _clean_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("query must not be blank.")
        return cleaned


class CreateCustomerDraftToolArgs(BaseModel):
    """Tool 3: create_customer_draft input schema (status=DRAFT, payment terms from settings)."""

    model_config = ConfigDict(extra="forbid")

    company_name: str = Field(min_length=1, max_length=200)
    country: str | None = Field(default=None, max_length=100)
    contact_name: str | None = Field(default=None, max_length=100)
    contact_email: str | None = Field(default=None, max_length=255)
    case_id: int | None = Field(default=None, ge=1)

    @field_validator("company_name")
    @classmethod
    def _clean_company_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("company_name must not be blank.")
        return cleaned


class SearchProductToolArgs(BaseModel):
    """Tool 4: search_product input schema."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=200, description="Part number or product name.")
    limit: int = Field(default=5, ge=1, le=20, description="Maximum number of ranked candidates.")

    @field_validator("query")
    @classmethod
    def _clean_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("query must not be blank.")
        return cleaned


class CheckInventoryToolArgs(BaseModel):
    """Tool 5: check_inventory input schema."""

    model_config = ConfigDict(extra="forbid")

    case_id: int = Field(ge=1, description="RFQ case ID whose line items will be checked.")


class RequestSupplierQuoteToolArgs(BaseModel):
    """Tool 6: request_supplier_quote input schema."""

    model_config = ConfigDict(extra="forbid")

    case_id: int = Field(ge=1, description="RFQ case ID with PROCUREMENT line items.")
    supplier_codes: list[str] | None = Field(
        default=None,
        description="Optional explicit ERP supplier codes (e.g. ['SUP-001']).",
    )
    due_days: int | None = Field(
        default=None,
        ge=1,
        le=90,
        description="Optional supplier response due window in days.",
    )


class CompareSupplierQuotesToolArgs(BaseModel):
    """Tool 7: compare_supplier_quotes input schema."""

    model_config = ConfigDict(extra="forbid")

    case_id: int = Field(ge=1, description="RFQ case ID with uploaded supplier quotes.")


class CalculatePriceToolArgs(BaseModel):
    """Tool 8: calculate_price strict SINGLE-FIELD input schema (DB-backed pricing only)."""

    model_config = ConfigDict(extra="forbid")

    case_id: int = Field(
        ge=1,
        description="RFQ case ID; all costs, quantities, markup, and margin rules come from DB.",
    )


class CreateQuotationToolArgs(BaseModel):
    """Tool 9: create_quotation strict single-field schema (all commercial terms from DB)."""

    model_config = ConfigDict(extra="forbid")

    case_id: int = Field(
        ge=1,
        description="RFQ case ID; pricing, payment terms, and validity are enforced from DB.",
    )


class SearchKnowledgeToolArgs(BaseModel):
    """Tool 10: search_knowledge input schema."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=2, max_length=500, description="Policy or catalog search query.")
    top_k: int = Field(default=5, ge=1, le=10, description="Maximum matching excerpts to return.")

    @field_validator("query")
    @classmethod
    def _clean_query(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("query must contain at least 2 non-whitespace characters.")
        return cleaned


class AskUserToolArgs(BaseModel):
    """Tool 11: ask_user input schema (creates PendingClarification and pauses run)."""

    model_config = ConfigDict(extra="forbid")

    case_id: int = Field(ge=1)
    clarification_type: ClarificationTypeLiteral
    question_text: str = Field(min_length=1, max_length=2000)
    target_case_item_id: int | None = Field(default=None, ge=1)
    options: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("question_text")
    @classmethod
    def _clean_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question_text must not be blank.")
        return cleaned


class DraftEmailToolArgs(BaseModel):
    """Tool 12: draft_email input schema (creates draft only; never sends external email)."""

    model_config = ConfigDict(extra="forbid")

    case_id: int = Field(ge=1)
    draft_type: DraftEmailTypeLiteral
    srfq_id: int | None = Field(default=None, ge=1)
    quotation_id: int | None = Field(default=None, ge=1)
    custom_note: str | None = Field(default=None, max_length=1000)
