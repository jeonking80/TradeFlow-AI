"""Pydantic v2 strict schemas for RPA Automation Dropzone Inbox & Rules (/api/v1/automation)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

InboxType = Literal["CUSTOMER_RFQ", "SUPPLIER_QUOTE"]
AutomationJobType = Literal[
    "WATCH_CUSTOMER_RFQ",
    "WATCH_SUPPLIER_QUOTE",
    "ERP_SCHEDULED_SYNC",
    "PLAYWRIGHT_ERP_CHECK",
]
AutomationJobStatus = Literal[
    "QUEUED",
    "RUNNING",
    "SUCCEEDED",
    "SKIPPED_DUPLICATE",
    "FAILED",
]


class AutomationJobItem(BaseModel):
    """Serialized automation_jobs record for list and detail endpoints."""

    id: int
    job_id: int
    job_type: str
    watched_file_path: str | None = None
    file_name: str | None = None
    file_sha256: str | None = None
    document_id: int | None = None
    case_id: int | None = None
    case_no: str | None = None
    status: AutomationJobStatus
    attempt_count: int = 1
    error_message: str | None = None
    result_summary_json: dict[str, Any] | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime


class AutomationDropResponse(BaseModel):
    """Response DTO for Web Dropzone Simulator, local inbox scan items, and job retry."""

    job_id: int
    job_type: str
    file_name: str
    file_hash_sha256: str
    status: AutomationJobStatus
    document_id: int | None = None
    case_id: int | None = None
    case_no: str | None = None
    existing_document_id: int | None = None
    existing_case_id: int | None = None
    agent_run_id: int | None = None
    message: str


class AutomationScanResponse(BaseModel):
    """Summary returned after POST /api/v1/automation/scan-inbox."""

    scanned_dir: str
    scanned_files: int
    succeeded_count: int
    skipped_duplicate_count: int
    failed_count: int
    jobs: list[AutomationDropResponse]


class AutomationJobListResponse(BaseModel):
    """Paginated response envelope for GET /api/v1/automation/jobs."""

    items: list[AutomationJobItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class AutomationRulesResponse(BaseModel):
    """Automation dropzone & folder watcher rule configuration."""

    enabled: bool
    auto_run_agent: bool
    deduplicate_by_sha256: bool
    watch_customer_rfq: bool
    watch_supplier_quote: bool
    inbox_directory: str


class AutomationRulesPatchRequest(BaseModel):
    """Partial update payload for automation rules (MANAGER only, strict extra=forbid)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    auto_run_agent: bool | None = None
    deduplicate_by_sha256: bool | None = None
    watch_customer_rfq: bool | None = None
    watch_supplier_quote: bool | None = None
    inbox_directory: str | None = Field(default=None, min_length=1, max_length=255)

    @field_validator(
        "enabled",
        "auto_run_agent",
        "deduplicate_by_sha256",
        "watch_customer_rfq",
        "watch_supplier_quote",
        mode="before",
    )
    @classmethod
    def _validate_strict_bool(cls, value: Any) -> Any:
        if value is not None and not isinstance(value, bool):
            raise ValueError("Automation rule toggle must be a boolean value.")
        return value

    @field_validator("inbox_directory")
    @classmethod
    def _validate_inbox_directory(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("inbox_directory must not be blank.")
        normalized = cleaned.replace("\\", "/")
        parts = [part for part in normalized.split("/") if part]
        if ".." in parts:
            raise ValueError("inbox_directory must not contain path traversal ('..').")
        return cleaned
