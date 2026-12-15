"""Mock ERP connectivity, master sync, sync logs, retry, fault proxy, and read-proxy router."""

from __future__ import annotations

import math
import time
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import AppError, ConflictError, ForbiddenError, NotFoundError
from app.core.security import get_current_user, require_manager
from app.db import get_db
from app.models.enums import PurchaseOrderStatus
from app.models.master import User
from app.models.operations import ErpSyncLog
from app.models.trade_docs import PurchaseOrder, PurchaseOrderItem
from app.schemas.erp import (
    SUPPORTED_FAULT_ENDPOINTS,
    ErpFaultInjectionRequest,
    ErpFaultInjectionStatusResponse,
    ErpHealthResponse,
    ErpMasterSyncResponse,
    ErpPurchasePricesListResponse,
    ErpSuppliersListResponse,
    ErpSyncLogItem,
    ErpSyncLogListResponse,
    ErpSyncRetryResponse,
    normalize_fault_endpoint,
)
from app.schemas.products import ErpPurchasePriceResponse, ErpSupplierResponse
from app.services.erp_client import (
    ErpClient,
    ErpUpstreamError,
    get_erp_client,
    sync_master_data,
    sync_purchase_order_to_erp,
)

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


@router.post("/sync-logs/{log_id}/retry", response_model=ErpSyncRetryResponse)
def retry_erp_sync_log(
    log_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ErpSyncRetryResponse:
    """Retry a FAILED ERP sync log entry (reusing the exact same UUID idempotency_key for POs)."""
    log = db.execute(select(ErpSyncLog).where(ErpSyncLog.id == log_id)).scalar_one_or_none()
    if log is None:
        raise NotFoundError(
            f"ERP sync log {log_id} was not found.",
            details={"log_id": log_id},
        )

    if log.status != "FAILED":
        raise ConflictError(
            f"ERP sync log {log_id} cannot be retried because its status is '{log.status}'.",
            code="SYNC_LOG_NOT_FAILED",
            details={"log_id": log_id, "status": log.status},
        )

    next_retry_count = int(log.retry_count) + 1

    if log.sync_type == "PO_REGISTER":
        if log.entity_id is None:
            raise ConflictError(
                f"ERP sync log {log_id} has no linked purchase order ID.",
                code="MISSING_ENTITY_ID",
                details={"log_id": log_id},
            )
        po = db.execute(
            select(PurchaseOrder).where(PurchaseOrder.id == log.entity_id)
        ).scalar_one_or_none()
        if po is None:
            raise NotFoundError(
                f"Purchase order {log.entity_id} referenced by sync log {log_id} was not found.",
                details={"log_id": log_id, "po_id": log.entity_id},
            )
        if po.status == PurchaseOrderStatus.CANCELLED.value:
            raise ConflictError(
                f"Purchase order {po.po_no} is CANCELLED and cannot be retried.",
                code="PO_CANCELLED",
                details={"po_id": po.id, "status": po.status},
            )
        items = list(
            db.execute(
                select(PurchaseOrderItem)
                .where(PurchaseOrderItem.purchase_order_id == po.id)
                .order_by(PurchaseOrderItem.line_no.asc())
            ).scalars()
        )
        po, succeeded = sync_purchase_order_to_erp(
            db,
            po=po,
            items=items,
            triggered_by=current_user.id,
            erp_client=erp_client,
            previous_retry_count=next_retry_count,
        )
        meta: dict[str, Any] = getattr(po, "_last_sync_meta", {})
        return ErpSyncRetryResponse(
            retried_log_id=log.id,
            new_log_id=meta.get("sync_log_id"),
            sync_type="PO_REGISTER",
            status="SUCCESS" if succeeded else "FAILED",
            idempotency_key=str(po.idempotency_key),
            retry_count=next_retry_count,
            erp_po_no=po.erp_po_no,
            idempotent_replay=bool(meta.get("idempotent_replay", False)),
            message=(
                f"Purchase order {po.po_no} synced to Mock ERP ({po.erp_po_no})."
                if succeeded
                else str(meta.get("error_message") or "Purchase order ERP retry failed.")
            ),
        )

    if log.sync_type in ("PRODUCTS_SYNC", "SUPPLIERS_SYNC"):
        try:
            result = sync_master_data(
                db=db,
                triggered_by=current_user.id,
                erp_client=erp_client,
                retry_count=next_retry_count,
            )
            sync_ids = result.get("sync_log_ids") or []
            new_log_id = int(sync_ids[-1]) if sync_ids else None
            return ErpSyncRetryResponse(
                retried_log_id=log.id,
                new_log_id=new_log_id,
                sync_type=log.sync_type,
                status="SUCCESS",
                idempotency_key=None,
                retry_count=next_retry_count,
                erp_po_no=None,
                idempotent_replay=False,
                message=(
                    f"Master data sync retry succeeded ({result['products_synced']} products, "
                    f"{result['suppliers_checked']} suppliers)."
                ),
            )
        except AppError as exc:
            latest_failed = db.execute(
                select(ErpSyncLog)
                .where(ErpSyncLog.sync_type == log.sync_type, ErpSyncLog.status == "FAILED")
                .order_by(ErpSyncLog.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            return ErpSyncRetryResponse(
                retried_log_id=log.id,
                new_log_id=latest_failed.id if latest_failed else None,
                sync_type=log.sync_type,
                status="FAILED",
                idempotency_key=None,
                retry_count=next_retry_count,
                erp_po_no=None,
                idempotent_replay=False,
                message=exc.message,
            )

    if log.sync_type == "PRICE_HISTORY_UPDATE":
        raw_req = dict(log.request_payload or {})
        price_payload = {
            k: raw_req[k]
            for k in (
                "part_number",
                "erp_supplier_code",
                "unit_price",
                "currency",
                "source_erp_po_no",
                "effective_date",
            )
            if k in raw_req and raw_req[k] is not None
        }
        if not price_payload:
            raise ConflictError(
                f"Sync log {log_id} does not contain a replayable purchase price payload.",
                code="INVALID_RETRY_PAYLOAD",
                details={"log_id": log_id},
            )
        started = time.perf_counter()
        try:
            resp = erp_client.record_purchase_price(price_payload)
            duration_ms = int((time.perf_counter() - started) * 1000)
            new_log = ErpSyncLog(
                sync_type="PRICE_HISTORY_UPDATE",
                direction="PUSH",
                entity_type=log.entity_type,
                entity_id=log.entity_id,
                idempotency_key=None,
                request_payload=raw_req,
                response_payload=resp,
                http_status=201,
                status="SUCCESS",
                retry_count=next_retry_count,
                error_message=None,
                duration_ms=duration_ms,
                triggered_by=current_user.id,
            )
            db.add(new_log)
            db.commit()
            db.refresh(new_log)
            return ErpSyncRetryResponse(
                retried_log_id=log.id,
                new_log_id=new_log.id,
                sync_type="PRICE_HISTORY_UPDATE",
                status="SUCCESS",
                idempotency_key=None,
                retry_count=next_retry_count,
                erp_po_no=str(raw_req.get("source_erp_po_no"))
                if raw_req.get("source_erp_po_no")
                else None,
                idempotent_replay=False,
                message="Purchase price history update retry succeeded.",
            )
        except (ErpUpstreamError, AppError) as exc:
            duration_ms = (
                exc.duration_ms
                if isinstance(exc, ErpUpstreamError) and exc.duration_ms is not None
                else int((time.perf_counter() - started) * 1000)
            )
            failed_log = ErpSyncLog(
                sync_type="PRICE_HISTORY_UPDATE",
                direction="PUSH",
                entity_type=log.entity_type,
                entity_id=log.entity_id,
                idempotency_key=None,
                request_payload=raw_req,
                response_payload=(
                    exc.upstream_body
                    if isinstance(exc, ErpUpstreamError) and isinstance(exc.upstream_body, dict)
                    else None
                ),
                http_status=exc.http_status if isinstance(exc, ErpUpstreamError) else None,
                status="FAILED",
                retry_count=next_retry_count,
                error_message=exc.message,
                duration_ms=duration_ms,
                triggered_by=current_user.id,
            )
            db.add(failed_log)
            db.commit()
            db.refresh(failed_log)
            return ErpSyncRetryResponse(
                retried_log_id=log.id,
                new_log_id=failed_log.id,
                sync_type="PRICE_HISTORY_UPDATE",
                status="FAILED",
                idempotency_key=None,
                retry_count=next_retry_count,
                erp_po_no=None,
                idempotent_replay=False,
                message=exc.message,
            )

    raise ConflictError(
        f"Sync type '{log.sync_type}' does not support automated retry.",
        code="RETRY_NOT_SUPPORTED",
        details={"log_id": log.id, "sync_type": log.sync_type},
    )


def _ensure_simulation_enabled() -> None:
    if not get_settings().erp_simulation_enabled:
        raise ForbiddenError(
            "ERP fault simulation proxy is disabled in this environment.",
            code="SIMULATION_DISABLED",
        )


@router.get("/simulate-failure", response_model=ErpFaultInjectionStatusResponse)
def get_erp_simulate_failure_status(
    _current_user: User = Depends(get_current_user),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ErpFaultInjectionStatusResponse:
    """Proxy Mock ERP fault injection status for the /system resilience console."""
    _ensure_simulation_enabled()
    payload = erp_client.get_fault_injection_status()
    return ErpFaultInjectionStatusResponse.model_validate(payload)


@router.post("/simulate-failure", response_model=ErpFaultInjectionStatusResponse)
def configure_erp_simulate_failure(
    payload: ErpFaultInjectionRequest,
    _current_user: User = Depends(require_manager),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ErpFaultInjectionStatusResponse:
    """Arm or clear a simulated Mock ERP failure rule (MANAGER only, simulation mode only)."""
    _ensure_simulation_enabled()
    normalized_endpoint = normalize_fault_endpoint(payload.target_endpoint)
    if normalized_endpoint not in SUPPORTED_FAULT_ENDPOINTS:
        supported = sorted(SUPPORTED_FAULT_ENDPOINTS)
        raise AppError(
            f"Unsupported fault injection target endpoint '{normalized_endpoint}'. "
            f"Supported endpoints: {', '.join(supported)}.",
            code="UNSUPPORTED_FAULT_ENDPOINT",
            status_code=422,
            details={
                "target_endpoint": normalized_endpoint,
                "supported_endpoints": supported,
            },
        )
    result = erp_client.configure_fault_injection(
        target_endpoint=normalized_endpoint,
        fail_next_n=payload.fail_next_n,
        status_code=payload.status_code,
        delay_seconds=payload.delay_seconds,
    )
    return ErpFaultInjectionStatusResponse.model_validate(result)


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
