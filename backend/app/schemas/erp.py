"""ERP health, master sync, sync logs, retry, fault-injection, and read-proxy schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.products import ErpPurchasePriceResponse, ErpSupplierResponse


class ErpHealthResponse(BaseModel):
    """Mock ERP connectivity status and round-trip latency."""

    status: Literal["connected", "degraded"]
    latency_ms: float
    erp_base_url: str
    details: dict[str, Any]


class ErpMasterSyncResponse(BaseModel):
    """Summary returned after POST /api/v1/erp/sync/master."""

    products_synced: int
    products_created: int
    products_updated: int
    suppliers_checked: int
    sync_log_ids: list[int]
    synced_at: datetime


class ErpSyncLogItem(BaseModel):
    """Audit log entry for Mock ERP synchronization and proxy calls."""

    id: int
    sync_type: str
    direction: str
    entity_type: str | None = None
    entity_id: int | None = None
    idempotency_key: uuid.UUID | None = None
    request_payload: dict[str, Any] | None = None
    response_payload: dict[str, Any] | None = None
    http_status: int | None = None
    status: str
    retry_count: int
    attempt_count: int
    error_message: str | None = None
    duration_ms: int | None = None
    triggered_by: int | None = None
    created_at: datetime


class ErpSyncLogListResponse(BaseModel):
    """Paginated list response for ERP sync audit logs."""

    items: list[ErpSyncLogItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class ErpSyncRetryResponse(BaseModel):
    """Result returned after POST /api/v1/erp/sync-logs/{log_id}/retry."""

    retried_log_id: int
    new_log_id: int | None = None
    sync_type: str
    status: str
    idempotency_key: str | None = None
    retry_count: int
    erp_po_no: str | None = None
    idempotent_replay: bool = False
    message: str


SUPPORTED_FAULT_ENDPOINTS: frozenset[str] = frozenset(
    {
        "POST /ERP/V1/PURCHASE-ORDERS",
        "POST /ERP/V1/INVENTORY/RESERVE",
    }
)


def normalize_fault_endpoint(raw: str) -> str:
    """Normalize a fault target endpoint by collapsing whitespace and uppercasing."""
    return " ".join(raw.strip().split()).upper()


class ErpFaultInjectionRequest(BaseModel):
    """Request payload for POST /api/v1/erp/simulate-failure."""

    model_config = ConfigDict(extra="forbid")

    target_endpoint: str = Field(
        default="POST /erp/v1/purchase-orders",
        min_length=1,
        max_length=120,
    )
    fail_next_n: int = Field(ge=0, le=100)
    status_code: Literal[500, 502, 503, 504] = 503
    delay_seconds: float = Field(default=0.0, ge=0.0, le=10.0)


class ErpFaultRuleItem(BaseModel):
    """Single active Mock ERP fault injection rule."""

    target_endpoint: str
    remaining_failures: int
    status_code: int
    delay_seconds: float


class ErpFaultInjectionStatusResponse(BaseModel):
    """Proxy response for Mock ERP fault injection status."""

    simulation_enabled: bool
    rules: list[ErpFaultRuleItem]


class ErpSuppliersListResponse(BaseModel):
    """Proxy response for Mock ERP GET /erp/v1/suppliers."""

    items: list[ErpSupplierResponse]
    total: int


class ErpPurchasePricesListResponse(BaseModel):
    """Proxy response for Mock ERP GET /erp/v1/purchase-prices."""

    items: list[ErpPurchasePriceResponse]
    total: int
