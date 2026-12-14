"""Mock ERP connectivity, master sync, sync audit logs, and read-proxy router."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db import get_db
from app.models.master import User
from app.models.operations import ErpSyncLog
from app.schemas.erp import (
    ErpHealthResponse,
    ErpMasterSyncResponse,
    ErpPurchasePricesListResponse,
    ErpSuppliersListResponse,
    ErpSyncLogItem,
    ErpSyncLogListResponse,
)
from app.schemas.products import ErpPurchasePriceResponse, ErpSupplierResponse
from app.services.erp_client import ErpClient, get_erp_client, sync_master_data

router = APIRouter(prefix="/erp", tags=["erp"])


@router.get("/health", response_model=ErpHealthResponse)
def erp_health(
    _current_user: User = Depends(get_current_user),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ErpHealthResponse:
    """Check connectivity and latency to the Mock ERP service."""
    result = erp_client.check_health()
    return ErpHealthResponse(**result)


@router.post("/sync/master", response_model=ErpMasterSyncResponse)
def sync_erp_master(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ErpMasterSyncResponse:
    """Synchronize product and supplier master data from Mock ERP into products_cache."""
    result = sync_master_data(
        db=db,
        triggered_by=current_user.id,
        erp_client=erp_client,
    )
    return ErpMasterSyncResponse(**result)


@router.get("/sync-logs", response_model=ErpSyncLogListResponse)
def list_erp_sync_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sync_type: str | None = Query(default=None, max_length=40),
    status_filter: str | None = Query(default=None, alias="status", max_length=20),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ErpSyncLogListResponse:
    """List ERP synchronization and proxy audit logs ordered newest first."""
    stmt = select(ErpSyncLog)
    if sync_type is not None and sync_type.strip():
        stmt = stmt.where(ErpSyncLog.sync_type == sync_type.strip())
    if status_filter is not None and status_filter.strip():
        stmt = stmt.where(ErpSyncLog.status == status_filter.strip())

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    logs = list(
        db.execute(
            stmt.order_by(ErpSyncLog.created_at.desc(), ErpSyncLog.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    items = [
        ErpSyncLogItem(
            id=log.id,
            sync_type=log.sync_type,
            direction=log.direction,
            entity_type=log.entity_type,
            entity_id=log.entity_id,
            idempotency_key=log.idempotency_key,
            request_payload=log.request_payload,
            response_payload=log.response_payload,
            http_status=log.http_status,
            status=log.status,
            retry_count=log.retry_count,
            attempt_count=log.retry_count + 1,
            error_message=log.error_message,
            duration_ms=log.duration_ms,
            triggered_by=log.triggered_by,
            created_at=log.created_at,
        )
        for log in logs
    ]
    return ErpSyncLogListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/suppliers", response_model=ErpSuppliersListResponse)
def list_erp_suppliers(
    part_number: str | None = Query(default=None, max_length=100),
    _current_user: User = Depends(get_current_user),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ErpSuppliersListResponse:
    """Proxy Mock ERP suppliers list for Master Data Suppliers view."""
    payload = erp_client.get_suppliers(part_number=part_number.strip() if part_number else None)
    raw_items = payload.get("items", [])
    items = [ErpSupplierResponse.model_validate(item) for item in raw_items]
    total = int(payload.get("total", len(items)))
    return ErpSuppliersListResponse(items=items, total=total)


@router.get("/purchase-prices", response_model=ErpPurchasePricesListResponse)
def list_erp_purchase_prices(
    part_number: str | None = Query(default=None, max_length=100),
    supplier_code: str | None = Query(default=None, max_length=50),
    erp_supplier_code: str | None = Query(default=None, max_length=50),
    _current_user: User = Depends(get_current_user),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ErpPurchasePricesListResponse:
    """Proxy Mock ERP purchase price history."""
    effective_supplier_code = (supplier_code or erp_supplier_code or "").strip() or None
    payload = erp_client.get_purchase_prices(
        part_number=part_number.strip() if part_number else None,
        supplier_code=effective_supplier_code,
    )
    raw_items = payload.get("items", [])
    items = [ErpPurchasePriceResponse.model_validate(item) for item in raw_items]
    total = int(payload.get("total", len(items)))
    return ErpPurchasePricesListResponse(items=items, total=total)
