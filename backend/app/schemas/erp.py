"""ERP health, master sync, sync logs, and read-proxy schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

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


class ErpSuppliersListResponse(BaseModel):
    """Proxy response for Mock ERP GET /erp/v1/suppliers."""

    items: list[ErpSupplierResponse]
    total: int


class ErpPurchasePricesListResponse(BaseModel):
    """Proxy response for Mock ERP GET /erp/v1/purchase-prices."""

    items: list[ErpPurchasePriceResponse]
    total: int
