"""HTTP client and master data synchronization service for Mock ERP."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import AppError, ErpRequestError, ErpUnavailableError
from app.models.master import ProductCache
from app.models.operations import ErpSyncLog
from app.models.trade_docs import PurchaseOrder, PurchaseOrderItem


class ErpUpstreamError(AppError):
    """Structured error carrying HTTP status and sanitized upstream details from Mock ERP."""

    status_code = 502
    default_code = "ERP_UPSTREAM_ERROR"

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        upstream_code: str | None = None,
        upstream_body: Any = None,
        duration_ms: int | None = None,
    ) -> None:
        self.http_status = http_status
        self.upstream_code = upstream_code
        self.upstream_body = upstream_body
        self.duration_ms = duration_ms
        mapped_status = 503 if http_status in (503, 504) else 502
        super().__init__(
            message,
            code=upstream_code or self.default_code,
            status_code=mapped_status,
            details={
                "upstream_status": http_status,
                "upstream_code": upstream_code,
                "duration_ms": duration_ms,
            },
        )


ErpClientError = ErpUpstreamError


def _validate_register_po_response(
    body: Any,
    *,
    expected_external_po_no: str | None = None,
    http_status: int | None = None,
    duration_ms: int | None = None,
) -> tuple[str, int | None]:
    """Validate mandatory fields on Mock ERP POST /purchase-orders 200/201 responses.

    Ensures a malformed 200/201 response (missing `erp_po_no`, missing/invalid
    `erp_po_id`/`id`, or mismatched `external_po_no`) raises `ERP_INVALID_RESPONSE`
    (HTTP 502) and never marks a local PurchaseOrder as `ERP_SYNCED`.
    """
    if not isinstance(body, dict):
        raise ErpUpstreamError(
            "Mock ERP purchase order response body is not a JSON object.",
            http_status=http_status,
            upstream_code="ERP_INVALID_RESPONSE",
            upstream_body=None,
            duration_ms=duration_ms,
        )

    raw_erp_po_no = body.get("erp_po_no")
    if not isinstance(raw_erp_po_no, str) or not raw_erp_po_no.strip():
        raise ErpUpstreamError(
            "Mock ERP purchase order response is missing a non-empty 'erp_po_no'.",
            http_status=http_status,
            upstream_code="ERP_INVALID_RESPONSE",
            upstream_body=body,
            duration_ms=duration_ms,
        )
    erp_po_no = raw_erp_po_no.strip()

    raw_erp_po_id = body.get("erp_po_id") if "erp_po_id" in body else body.get("id")
    parsed_erp_po_id: int
    if isinstance(raw_erp_po_id, int) and not isinstance(raw_erp_po_id, bool) and raw_erp_po_id > 0:
        parsed_erp_po_id = raw_erp_po_id
    elif isinstance(raw_erp_po_id, str) and raw_erp_po_id.strip():
        stripped_id = raw_erp_po_id.strip()
        if stripped_id.isascii() and stripped_id.isdigit():
            numeric_id = int(stripped_id)
            if numeric_id <= 0:
                raise ErpUpstreamError(
                    "Mock ERP purchase order response contains a non-positive 'erp_po_id'.",
                    http_status=http_status,
                    upstream_code="ERP_INVALID_RESPONSE",
                    upstream_body=body,
                    duration_ms=duration_ms,
                )
            parsed_erp_po_id = numeric_id
        else:
            raise ErpUpstreamError(
                "Mock ERP purchase order response contains a non-numeric 'erp_po_id'.",
                http_status=http_status,
                upstream_code="ERP_INVALID_RESPONSE",
                upstream_body=body,
                duration_ms=duration_ms,
            )
    else:
        raise ErpUpstreamError(
            "Mock ERP purchase order response is missing a valid 'erp_po_id'.",
            http_status=http_status,
            upstream_code="ERP_INVALID_RESPONSE",
            upstream_body=body,
            duration_ms=duration_ms,
        )

    if "external_po_no" in body and body["external_po_no"] is not None:
        resp_ext = body["external_po_no"]
        if not isinstance(resp_ext, str) or not resp_ext.strip():
            raise ErpUpstreamError(
                "Mock ERP purchase order response contains an invalid 'external_po_no'.",
                http_status=http_status,
                upstream_code="ERP_INVALID_RESPONSE",
                upstream_body=body,
                duration_ms=duration_ms,
            )
        if (
            expected_external_po_no is not None
            and resp_ext.strip() != str(expected_external_po_no).strip()
        ):
            raise ErpUpstreamError(
                (
                    f"Mock ERP returned mismatched external_po_no '{resp_ext.strip()}' "
                    f"(expected '{str(expected_external_po_no).strip()}')."
                ),
                http_status=http_status,
                upstream_code="ERP_INVALID_RESPONSE",
                upstream_body=body,
                duration_ms=duration_ms,
            )

    return erp_po_no, parsed_erp_po_id


def _format_money_str(value: Decimal | int | str) -> str:
    quantized = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{quantized:.2f}"


def _sanitize_error_message(message: str, max_len: int = 500) -> str:
    cleaned = " ".join(str(message).split())
    return cleaned[:max_len] if cleaned else "Mock ERP upstream request failed."


def _map_supplier_cache_entry(sup: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Mock ERP supplier response into the products_cache.suppliers_json format."""
    lead_time_days = (
        sup.get("lead_time_days")
        if sup.get("lead_time_days") is not None
        else sup.get("default_lead_time_days")
    )
    last_purchase_price = (
        sup.get("last_quoted_price")
        if "last_quoted_price" in sup
        else sup.get("last_purchase_price")
    )
    return {
        "erp_supplier_id": sup.get("id"),
        "erp_supplier_code": sup.get("supplier_code"),
        "supplier_name": sup.get("supplier_name"),
        "country": sup.get("country"),
        "contact_email": sup.get("contact_email"),
        "lead_time_days": lead_time_days,
        "last_purchase_price": last_purchase_price,
        "is_preferred": sup.get("is_preferred"),
    }


class ErpClient:
    """Synchronous httpx client for communicating with the isolated Mock ERP REST API."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 5.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.erp_base_url).rstrip("/")
        self._api_key = api_key if api_key is not None else settings.erp_api_key
        self.timeout = timeout
        self._transport = transport

    def _build_client(self, *, include_api_key: bool = True) -> httpx.Client:
        headers: dict[str, str] = {"Accept": "application/json"}
        if include_api_key and self._api_key:
            headers["X-ERP-API-Key"] = self._api_key
        kwargs: dict[str, Any] = {
            "base_url": self.base_url,
            "timeout": self.timeout,
            "headers": headers,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        include_api_key: bool = True,
    ) -> tuple[dict[str, Any], int, int]:
        """Execute an HTTP request against Mock ERP and return (json_body, status_code, ms)."""
        started = time.perf_counter()
        try:
            with self._build_client(include_api_key=include_api_key) as client:
                response = client.request(method, path, params=params)
        except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError) as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            raise ErpUnavailableError(
                "Mock ERP service is currently unreachable or timed out.",
                details={
                    "endpoint": path,
                    "error_type": type(exc).__name__,
                    "duration_ms": elapsed_ms,
                },
            ) from exc
        except httpx.HTTPError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            raise ErpUnavailableError(
                "Failed to communicate with Mock ERP service.",
                details={
                    "endpoint": path,
                    "error_type": type(exc).__name__,
                    "duration_ms": elapsed_ms,
                },
            ) from exc

        elapsed_ms = int((time.perf_counter() - started) * 1000)

        if response.status_code in (503, 504):
            raise ErpUnavailableError(
                f"Mock ERP service returned temporary error ({response.status_code}).",
                details={
                    "endpoint": path,
                    "upstream_status": response.status_code,
                    "duration_ms": elapsed_ms,
                },
            )

        if response.status_code < 200 or response.status_code >= 300:
            upstream_detail: Any = None
            try:
                upstream_detail = response.json()
            except ValueError:
                upstream_detail = response.text[:300]
            raise ErpRequestError(
                f"Mock ERP request to '{path}' failed with status {response.status_code}.",
                details={
                    "endpoint": path,
                    "upstream_status": response.status_code,
                    "upstream_body": upstream_detail,
                    "duration_ms": elapsed_ms,
                },
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ErpRequestError(
                f"Mock ERP returned invalid JSON for '{path}'.",
                details={
                    "endpoint": path,
                    "upstream_status": response.status_code,
                    "duration_ms": elapsed_ms,
                },
            ) from exc

        if not isinstance(payload, dict):
            raise ErpRequestError(
                f"Mock ERP returned unexpected payload type for '{path}'.",
                details={
                    "endpoint": path,
                    "upstream_status": response.status_code,
                    "duration_ms": elapsed_ms,
                },
            )

        return payload, response.status_code, elapsed_ms

    def check_health(self) -> dict[str, Any]:
        """Check Mock ERP connectivity and return status + latency in milliseconds."""
        started = time.perf_counter()
        try:
            with self._build_client(include_api_key=False) as client:
                response = client.get("/erp/v1/health")
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            if 200 <= response.status_code < 300:
                try:
                    details = response.json()
                except ValueError:
                    details = {"raw": response.text[:200]}
                return {
                    "status": "connected",
                    "latency_ms": latency_ms,
                    "erp_base_url": self.base_url,
                    "details": details if isinstance(details, dict) else {"body": details},
                }
            return {
                "status": "degraded",
                "latency_ms": latency_ms,
                "erp_base_url": self.base_url,
                "details": {
                    "upstream_status": response.status_code,
                    "error": response.text[:200],
                },
            }
        except httpx.HTTPError as exc:
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return {
                "status": "degraded",
                "latency_ms": latency_ms,
                "erp_base_url": self.base_url,
                "details": {
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                },
            }

    def get_products(self) -> dict[str, Any]:
        """Fetch product master list from Mock ERP."""
        payload, _, _ = self._request_json("GET", "/erp/v1/products")
        return payload

    def get_product(self, part_number: str) -> dict[str, Any]:
        """Fetch a single product by part number from Mock ERP."""
        encoded = quote(part_number, safe="")
        payload, _, _ = self._request_json("GET", f"/erp/v1/products/{encoded}")
        return payload

    def get_inventory(self, part_numbers: list[str] | None = None) -> dict[str, Any]:
        """Fetch batch inventory levels from Mock ERP."""
        params: dict[str, Any] | None = None
        if part_numbers:
            params = {"part_numbers": ",".join(part_numbers)}
        payload, _, _ = self._request_json("GET", "/erp/v1/inventory", params=params)
        return payload

    def get_product_inventory(self, part_number: str) -> dict[str, Any]:
        """Fetch real-time inventory for a single part number from Mock ERP."""
        encoded = quote(part_number, safe="")
        payload, _, _ = self._request_json("GET", f"/erp/v1/inventory/{encoded}")
        return payload

    def get_suppliers(self, part_number: str | None = None) -> dict[str, Any]:
        """Fetch suppliers from Mock ERP, optionally filtered by part number."""
        params: dict[str, Any] | None = None
        if part_number:
            params = {"part_number": part_number}
        payload, _, _ = self._request_json("GET", "/erp/v1/suppliers", params=params)
        return payload

    def get_purchase_prices(
        self,
        part_number: str | None = None,
        supplier_code: str | None = None,
    ) -> dict[str, Any]:
        """Fetch purchase price history from Mock ERP."""
        params: dict[str, Any] = {}
        if part_number:
            params["part_number"] = part_number
        if supplier_code:
            params["supplier_code"] = supplier_code
        payload, _, _ = self._request_json(
            "GET",
            "/erp/v1/purchase-prices",
            params=params or None,
        )
        return payload

    def fetch_and_log_inventory(
        self,
        db: Session,
        *,
        product: ProductCache,
        triggered_by: int | None = None,
    ) -> dict[str, Any]:
        """Query Mock ERP inventory for one product and audit log INVENTORY_CHECK."""
        encoded = quote(product.part_number, safe="")
        path = f"/erp/v1/inventory/{encoded}"
        req_payload: dict[str, object] = {"part_number": product.part_number}
        try:
            payload, http_status, duration_ms = self._request_json("GET", path)
        except AppError as exc:
            db.rollback()
            upstream_status = (
                exc.details.get("upstream_status") if isinstance(exc.details, dict) else None
            )
            duration = exc.details.get("duration_ms") if isinstance(exc.details, dict) else None
            log_entry = ErpSyncLog(
                sync_type="INVENTORY_CHECK",
                direction="PULL",
                entity_type="PRODUCT",
                entity_id=product.id,
                request_payload=req_payload,
                response_payload=None,
                http_status=int(upstream_status) if isinstance(upstream_status, int) else None,
                status="FAILED",
                retry_count=0,
                error_message=exc.message,
                duration_ms=int(duration) if isinstance(duration, int) else None,
                triggered_by=triggered_by,
            )
            db.add(log_entry)
            db.commit()
            raise

        log_entry = ErpSyncLog(
            sync_type="INVENTORY_CHECK",
            direction="PULL",
            entity_type="PRODUCT",
            entity_id=product.id,
            request_payload=req_payload,
            response_payload=payload,
            http_status=http_status,
            status="SUCCESS",
            retry_count=0,
            error_message=None,
            duration_ms=duration_ms,
            triggered_by=triggered_by,
        )
        db.add(log_entry)
        db.commit()
        return payload

    def _request_write_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any], int]:
        """Execute a JSON write/admin request against Mock ERP returning (status, body, ms)."""
        started = time.perf_counter()
        try:
            with self._build_client(include_api_key=True) as client:
                response = client.request(
                    method,
                    path,
                    json=json_body,
                    headers=extra_headers,
                )
        except httpx.TimeoutException as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            raise ErpUpstreamError(
                f"Mock ERP request to '{path}' timed out.",
                http_status=504,
                upstream_code="ERP_TIMEOUT",
                duration_ms=elapsed_ms,
            ) from exc
        except (httpx.ConnectError, httpx.NetworkError, httpx.HTTPError) as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            raise ErpUpstreamError(
                f"Mock ERP service is unreachable ({type(exc).__name__}).",
                http_status=503,
                upstream_code="ERP_UNAVAILABLE",
                duration_ms=elapsed_ms,
            ) from exc

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        parsed_body: Any = None
        try:
            parsed_body = response.json()
        except ValueError:
            parsed_body = None

        if response.status_code < 200 or response.status_code >= 300:
            upstream_code: str | None = None
            upstream_msg = f"Mock ERP returned HTTP {response.status_code} for '{path}'."
            if isinstance(parsed_body, dict):
                if isinstance(parsed_body.get("code"), str):
                    upstream_code = parsed_body["code"]
                if isinstance(parsed_body.get("message"), str) and parsed_body["message"].strip():
                    upstream_msg = parsed_body["message"].strip()
            raise ErpUpstreamError(
                _sanitize_error_message(upstream_msg),
                http_status=response.status_code,
                upstream_code=upstream_code,
                upstream_body=parsed_body if isinstance(parsed_body, dict) else None,
                duration_ms=elapsed_ms,
            )

        if not isinstance(parsed_body, dict):
            raise ErpUpstreamError(
                f"Mock ERP returned unexpected response body for '{path}'.",
                http_status=response.status_code,
                upstream_code="ERP_INVALID_RESPONSE",
                duration_ms=elapsed_ms,
            )

        return response.status_code, parsed_body, elapsed_ms

    def register_purchase_order(
        self,
        payload: dict[str, Any],
        *,
        idempotency_key: str,
        simulate_failure: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Register a purchase order in Mock ERP using an RFC 4122 UUID Idempotency-Key."""
        headers: dict[str, str] = {"Idempotency-Key": idempotency_key}
        if simulate_failure:
            headers["X-ERP-Simulate-Failure"] = simulate_failure
        http_status, body, elapsed_ms = self._request_write_json(
            "POST",
            "/erp/v1/purchase-orders",
            json_body=payload,
            extra_headers=headers,
        )
        expected_ext = payload.get("external_po_no")
        _validate_register_po_response(
            body,
            expected_external_po_no=str(expected_ext) if expected_ext is not None else None,
            http_status=http_status,
            duration_ms=elapsed_ms,
        )
        return http_status, body

    def record_purchase_price(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Record confirmed supplier unit cost in Mock ERP purchase price history."""
        _, body, _ = self._request_write_json(
            "POST",
            "/erp/v1/purchase-prices",
            json_body=payload,
        )
        return body

    def reserve_inventory(
        self,
        items: list[dict[str, Any]],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Reserve available inventory quantities in Mock ERP atomically."""
        extra_headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        _, body, _ = self._request_write_json(
            "POST",
            "/erp/v1/inventory/reserve",
            json_body={"items": items},
            extra_headers=extra_headers,
        )
        return body

    def release_inventory(
        self,
        items: list[dict[str, Any]],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Release reserved inventory quantities in Mock ERP."""
        extra_headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        _, body, _ = self._request_write_json(
            "POST",
            "/erp/v1/inventory/release",
            json_body={"items": items},
            extra_headers=extra_headers,
        )
        return body

    def configure_fault_injection(
        self,
        target_endpoint: str,
        fail_next_n: int,
        status_code: int = 503,
        delay_seconds: float = 0.0,
    ) -> dict[str, Any]:
        """Configure Mock ERP stateful fault injection rule (simulation mode only)."""
        _, body, _ = self._request_write_json(
            "POST",
            "/erp/v1/admin/fault-injection",
            json_body={
                "target_endpoint": target_endpoint,
                "fail_next_n": fail_next_n,
                "status_code": status_code,
                "delay_seconds": delay_seconds,
            },
        )
        return body

    def get_fault_injection_status(self) -> dict[str, Any]:
        """Fetch active Mock ERP fault injection rules."""
        _, body, _ = self._request_write_json("GET", "/erp/v1/admin/fault-injection")
        return body

    def sync_master_data(
        self,
        db: Session,
        triggered_by: int | None = None,
        retry_count: int = 0,
    ) -> dict[str, Any]:
        """Synchronize products and suppliers from Mock ERP while preserving product_trade_meta."""
        return sync_master_data(
            db=db,
            triggered_by=triggered_by,
            erp_client=self,
            retry_count=retry_count,
        )


def sync_purchase_order_to_erp(
    db: Session,
    *,
    po: PurchaseOrder,
    items: list[PurchaseOrderItem],
    triggered_by: int | None,
    erp_client: ErpClient,
    previous_retry_count: int = 0,
) -> tuple[PurchaseOrder, bool]:
    """Push a local PurchaseOrder to Mock ERP using its immutable UUID idempotency_key.

    On 200/201: transitions PO to ERP_SYNCED, persists PO_REGISTER SUCCESS log, and
    records each line item unit_cost to Mock ERP purchase price history.
    On 5xx/network/timeout/4xx error: transitions PO to ERP_SYNC_FAILED, persists
    PO_REGISTER FAILED log, and returns (po, False) without raising HTTP 500.
    """
    ordered_items = sorted(items, key=lambda row: (row.line_no, row.id))
    supplier_code = po.erp_supplier_code or f"SUP-{po.erp_supplier_id:03d}"
    currency = po.currency.strip() if po.currency else "USD"
    po_payload: dict[str, Any] = {
        "external_po_no": po.po_no,
        "erp_supplier_code": supplier_code,
        "currency": currency,
        "total_amount": _format_money_str(po.total_amount),
        "expected_delivery_date": (
            po.expected_delivery_date.isoformat()
            if po.expected_delivery_date is not None
            else None
        ),
        "items": [
            {
                "part_number": item.part_number,
                "quantity": int(item.quantity),
                "unit_cost": _format_money_str(item.unit_cost),
            }
            for item in ordered_items
        ],
    }

    started = time.perf_counter()
    try:
        http_status, resp_body = erp_client.register_purchase_order(
            po_payload,
            idempotency_key=str(po.idempotency_key),
        )
        duration_ms = int((time.perf_counter() - started) * 1000)
        erp_po_no, parsed_erp_po_id = _validate_register_po_response(
            resp_body,
            expected_external_po_no=po.po_no,
            http_status=http_status,
            duration_ms=duration_ms,
        )
    except (ErpUpstreamError, AppError) as exc:
        duration_ms = (
            exc.duration_ms
            if isinstance(exc, ErpUpstreamError) and exc.duration_ms is not None
            else int((time.perf_counter() - started) * 1000)
        )
        err_http_status: int | None = None
        resp_payload: dict[str, Any] | None = None
        if isinstance(exc, ErpUpstreamError):
            err_http_status = exc.http_status
            resp_payload = exc.upstream_body if isinstance(exc.upstream_body, dict) else None
        elif isinstance(exc.details, dict) and isinstance(exc.details.get("upstream_status"), int):
            err_http_status = int(exc.details["upstream_status"])

        sanitized_msg = _sanitize_error_message(exc.message)
        po.status = "ERP_SYNC_FAILED"
        db.add(po)
        failed_log = ErpSyncLog(
            sync_type="PO_REGISTER",
            direction="PUSH",
            entity_type="PURCHASE_ORDER",
            entity_id=po.id,
            idempotency_key=po.idempotency_key,
            request_payload=po_payload,
            response_payload=resp_payload,
            http_status=err_http_status,
            status="FAILED",
            retry_count=previous_retry_count,
            error_message=sanitized_msg,
            duration_ms=duration_ms,
            triggered_by=triggered_by,
        )
        db.add(failed_log)
        db.commit()
        db.refresh(po)
        db.refresh(failed_log)
        po._last_sync_meta = {  # type: ignore[attr-defined]
            "sync_log_id": failed_log.id,
            "idempotent_replay": False,
            "retry_count": previous_retry_count,
            "purchase_price_recorded_to_erp": False,
            "error_message": sanitized_msg,
        }
        return po, False

    idempotent_replay = bool(resp_body.get("idempotent_replay", False))

    po.status = "ERP_SYNCED"
    po.erp_po_no = erp_po_no
    if parsed_erp_po_id is not None:
        po.erp_po_id = parsed_erp_po_id
    po.erp_synced_at = datetime.now(UTC)
    db.add(po)

    po_log = ErpSyncLog(
        sync_type="PO_REGISTER",
        direction="PUSH",
        entity_type="PURCHASE_ORDER",
        entity_id=po.id,
        idempotency_key=po.idempotency_key,
        request_payload=po_payload,
        response_payload=resp_body,
        http_status=http_status,
        status="SUCCESS",
        retry_count=previous_retry_count,
        error_message=None,
        duration_ms=duration_ms,
        triggered_by=triggered_by,
    )
    db.add(po_log)
    db.commit()
    db.refresh(po)
    db.refresh(po_log)

    # Record each line item's unit cost into Mock ERP purchase price history on first sync only.
    # On idempotent_replay, Mock ERP already stored the price history during initial registration.
    all_prices_ok = bool(ordered_items)
    if not idempotent_replay:
        for item in ordered_items:
            price_req: dict[str, Any] = {
                "part_number": item.part_number,
                "erp_supplier_code": supplier_code,
                "unit_price": _format_money_str(item.unit_cost),
                "currency": currency,
            }
            if erp_po_no:
                price_req["source_erp_po_no"] = erp_po_no

            log_req_payload: dict[str, object] = {
                **price_req,
                "case_item_id": item.case_item_id,
                "po_no": po.po_no,
            }
            price_started = time.perf_counter()
            try:
                price_resp = erp_client.record_purchase_price(price_req)
                price_ms = int((time.perf_counter() - price_started) * 1000)
                db.add(
                    ErpSyncLog(
                        sync_type="PRICE_HISTORY_UPDATE",
                        direction="PUSH",
                        entity_type="PURCHASE_ORDER",
                        entity_id=po.id,
                        idempotency_key=None,
                        request_payload=log_req_payload,
                        response_payload=price_resp,
                        http_status=201,
                        status="SUCCESS",
                        retry_count=0,
                        error_message=None,
                        duration_ms=price_ms,
                        triggered_by=triggered_by,
                    )
                )
            except (ErpUpstreamError, AppError) as price_exc:
                all_prices_ok = False
                price_ms = (
                    price_exc.duration_ms
                    if isinstance(price_exc, ErpUpstreamError)
                    and price_exc.duration_ms is not None
                    else int((time.perf_counter() - price_started) * 1000)
                )
                price_status = (
                    price_exc.http_status if isinstance(price_exc, ErpUpstreamError) else None
                )
                db.add(
                    ErpSyncLog(
                        sync_type="PRICE_HISTORY_UPDATE",
                        direction="PUSH",
                        entity_type="PURCHASE_ORDER",
                        entity_id=po.id,
                        idempotency_key=None,
                        request_payload=log_req_payload,
                        response_payload=(
                            price_exc.upstream_body
                            if isinstance(price_exc, ErpUpstreamError)
                            and isinstance(price_exc.upstream_body, dict)
                            else None
                        ),
                        http_status=price_status,
                        status="FAILED",
                        retry_count=0,
                        error_message=_sanitize_error_message(price_exc.message),
                        duration_ms=price_ms,
                        triggered_by=triggered_by,
                    )
                )
        db.commit()

    po._last_sync_meta = {  # type: ignore[attr-defined]
        "sync_log_id": po_log.id,
        "idempotent_replay": idempotent_replay,
        "retry_count": previous_retry_count,
        "purchase_price_recorded_to_erp": all_prices_ok,
        "error_message": None,
    }
    return po, True


def get_erp_client() -> ErpClient:
    """FastAPI dependency returning a configured Mock ERP client."""
    return ErpClient()


def sync_master_data(
    db: Session,
    triggered_by: int | None = None,
    erp_client: ErpClient | None = None,
    retry_count: int = 0,
) -> dict[str, Any]:
    """Pull product and supplier master data from Mock ERP into products_cache and erp_sync_logs.

    Source of Truth rule:
    - Mock ERP owns product master fields (part_number, product_name, spec, category, unit,
      manufacturer, is_active) and product-supplier mappings (suppliers_json).
    - TradeFlow AI owns product_trade_meta (hs_code, origin_country, notes); this function
      NEVER overwrites or deletes existing product_trade_meta rows.
    """
    client = erp_client or get_erp_client()
    synced_at = datetime.now(UTC)
    sync_log_ids: list[int] = []

    # 1) Pull products from Mock ERP
    products_request_payload: dict[str, object] = {"endpoint": "/erp/v1/products"}
    try:
        products_payload, prod_http_status, prod_duration_ms = client._request_json(
            "GET",
            "/erp/v1/products",
        )
    except AppError as exc:
        db.rollback()
        upstream_status = (
            exc.details.get("upstream_status") if isinstance(exc.details, dict) else None
        )
        duration = exc.details.get("duration_ms") if isinstance(exc.details, dict) else None
        failed_log = ErpSyncLog(
            sync_type="PRODUCTS_SYNC",
            direction="PULL",
            entity_type="PRODUCT",
            request_payload=products_request_payload,
            response_payload=None,
            http_status=int(upstream_status) if isinstance(upstream_status, int) else None,
            status="FAILED",
            retry_count=retry_count,
            error_message=exc.message,
            duration_ms=int(duration) if isinstance(duration, int) else None,
            triggered_by=triggered_by,
        )
        db.add(failed_log)
        db.commit()
        raise

    synced_active_products: list[ProductCache] = []
    products_created = 0
    products_updated = 0

    try:
        raw_products = products_payload.get("items")
        if not isinstance(raw_products, list):
            raise ValueError("Mock ERP /erp/v1/products response 'items' must be a list.")

        # Deduplicate incoming products in memory (last write wins by part_number and id)
        dedup_by_pn: dict[str, dict[str, Any]] = {}
        for item in raw_products:
            if not isinstance(item, dict):
                raise ValueError("Mock ERP product entry must be a JSON object.")
            erp_product_id = int(item["id"])
            part_number = str(item["part_number"]).strip()
            product_name = str(item["product_name"]).strip()
            if not part_number or not product_name:
                raise ValueError("Mock ERP product must include non-empty part_number and name.")
            parsed = {
                "erp_product_id": erp_product_id,
                "part_number": part_number,
                "product_name": product_name,
                "spec": item.get("spec") if "spec" in item else item.get("specification"),
                "category": item.get("category"),
                "unit": str(item.get("unit") or "EA").strip() or "EA",
                "manufacturer": item.get("manufacturer"),
                "is_active": bool(item.get("is_active", True)),
            }
            for stale_pn in [
                pn
                for pn, existing_val in dedup_by_pn.items()
                if existing_val["erp_product_id"] == erp_product_id and pn != part_number
            ]:
                del dedup_by_pn[stale_pn]
            dedup_by_pn[part_number] = parsed

        incoming_products = list(dedup_by_pn.values())
        all_existing = list(db.execute(select(ProductCache)).scalars())
        by_pn: dict[str, ProductCache] = {row.part_number: row for row in all_existing}
        by_erp_id: dict[int, ProductCache] = {row.erp_product_id: row for row in all_existing}

        # Match incoming rows to existing ProductCache rows (prefer part_number to keep SoT link)
        matched_pairs: list[tuple[dict[str, Any], ProductCache | None]] = []
        claimed_ids: set[int] = set()
        for parsed in incoming_products:
            existing = by_pn.get(parsed["part_number"])
            if existing is not None:
                claimed_ids.add(existing.id)
            matched_pairs.append((parsed, existing))

        resolved_pairs: list[tuple[dict[str, Any], ProductCache | None]] = []
        for parsed, existing in matched_pairs:
            if existing is None:
                candidate = by_erp_id.get(parsed["erp_product_id"])
                if candidate is not None and candidate.id not in claimed_ids:
                    existing = candidate
                    claimed_ids.add(candidate.id)
            resolved_pairs.append((parsed, existing))

        # Avoid UNIQUE(erp_product_id) collisions during swaps/reassignments by staging
        # colliding rows to temporary negative IDs (-row.id) before applying final values.
        target_erp_ids: dict[int, int] = {}
        for parsed, existing in resolved_pairs:
            target_id = parsed["erp_product_id"]
            if existing is None or existing.erp_product_id != target_id:
                target_erp_ids[target_id] = existing.id if existing is not None else -1

        rows_to_park: list[ProductCache] = []
        for row in all_existing:
            if (
                row.erp_product_id in target_erp_ids
                and target_erp_ids[row.erp_product_id] != row.id
            ):
                rows_to_park.append(row)

        if rows_to_park:
            for row in rows_to_park:
                row.erp_product_id = -row.id
                db.add(row)
            db.flush()

        for parsed, existing in resolved_pairs:
            if existing is None:
                new_row = ProductCache(
                    erp_product_id=parsed["erp_product_id"],
                    part_number=parsed["part_number"],
                    product_name=parsed["product_name"],
                    specification=parsed["spec"],
                    category=parsed["category"],
                    unit=parsed["unit"],
                    manufacturer=parsed["manufacturer"],
                    is_active=parsed["is_active"],
                    synced_at=synced_at,
                )
                db.add(new_row)
                products_created += 1
                if new_row.is_active:
                    synced_active_products.append(new_row)
            else:
                existing.erp_product_id = parsed["erp_product_id"]
                existing.part_number = parsed["part_number"]
                existing.product_name = parsed["product_name"]
                existing.specification = parsed["spec"]
                existing.category = parsed["category"]
                existing.unit = parsed["unit"]
                existing.manufacturer = parsed["manufacturer"]
                existing.is_active = parsed["is_active"]
                existing.synced_at = synced_at
                db.add(existing)
                products_updated += 1
                if existing.is_active:
                    synced_active_products.append(existing)

        products_synced = products_created + products_updated
        products_log = ErpSyncLog(
            sync_type="PRODUCTS_SYNC",
            direction="PULL",
            entity_type="PRODUCT",
            request_payload=products_request_payload,
            response_payload={
                "total": int(products_payload.get("total", len(incoming_products))),
                "products_synced": products_synced,
                "products_created": products_created,
                "products_updated": products_updated,
            },
            http_status=prod_http_status,
            status="SUCCESS",
            retry_count=retry_count,
            error_message=None,
            duration_ms=prod_duration_ms,
            triggered_by=triggered_by,
        )
        db.add(products_log)
        db.commit()
        db.refresh(products_log)
        sync_log_ids.append(products_log.id)
    except (KeyError, TypeError, ValueError, SQLAlchemyError) as exc:
        db.rollback()
        failed_persist_log = ErpSyncLog(
            sync_type="PRODUCTS_SYNC",
            direction="PULL",
            entity_type="PRODUCT",
            request_payload=products_request_payload,
            response_payload=None,
            http_status=prod_http_status,
            status="FAILED",
            retry_count=retry_count,
            error_message=str(exc),
            duration_ms=prod_duration_ms,
            triggered_by=triggered_by,
        )
        db.add(failed_persist_log)
        db.commit()
        raise ErpRequestError(
            f"Failed to process or persist Mock ERP product master data: {exc}",
            details={
                "endpoint": "/erp/v1/products",
                "error_type": type(exc).__name__,
            },
        ) from exc

    # 2) Pull suppliers and populate products_cache.suppliers_json per active synced product
    suppliers_request_payload: dict[str, object] = {"endpoint": "/erp/v1/suppliers"}
    sup_started = time.perf_counter()
    sup_http_status: int | None = None
    try:
        suppliers_payload, sup_http_status, _ = client._request_json(
            "GET",
            "/erp/v1/suppliers",
        )
        raw_suppliers = suppliers_payload.get("items")
        if not isinstance(raw_suppliers, list):
            raise ValueError("Mock ERP /erp/v1/suppliers response 'items' must be a list.")
        suppliers_checked = len(raw_suppliers)

        for product in synced_active_products:
            prod_sup_payload = client.get_suppliers(part_number=product.part_number)
            prod_sup_items = prod_sup_payload.get("items", [])
            if not isinstance(prod_sup_items, list):
                raise ValueError(
                    f"Mock ERP suppliers response for '{product.part_number}' must be a list."
                )
            product.suppliers_json = [
                _map_supplier_cache_entry(sup)
                for sup in prod_sup_items
                if isinstance(sup, dict)
            ]
            db.add(product)

        sup_duration_ms = int((time.perf_counter() - sup_started) * 1000)
        suppliers_log = ErpSyncLog(
            sync_type="SUPPLIERS_SYNC",
            direction="PULL",
            entity_type="SUPPLIER",
            request_payload=suppliers_request_payload,
            response_payload={
                "total": int(suppliers_payload.get("total", suppliers_checked)),
                "suppliers_checked": suppliers_checked,
                "products_supplier_cache_updated": len(synced_active_products),
            },
            http_status=sup_http_status,
            status="SUCCESS",
            retry_count=retry_count,
            error_message=None,
            duration_ms=sup_duration_ms,
            triggered_by=triggered_by,
        )
        db.add(suppliers_log)
        db.commit()
        db.refresh(suppliers_log)
        sync_log_ids.append(suppliers_log.id)
    except (AppError, KeyError, TypeError, ValueError, SQLAlchemyError) as exc:
        db.rollback()
        sup_duration_ms = int((time.perf_counter() - sup_started) * 1000)
        upstream_status = (
            exc.details.get("upstream_status")
            if isinstance(exc, AppError) and isinstance(exc.details, dict)
            else sup_http_status
        )
        err_msg = exc.message if isinstance(exc, AppError) else str(exc)
        failed_sup_log = ErpSyncLog(
            sync_type="SUPPLIERS_SYNC",
            direction="PULL",
            entity_type="SUPPLIER",
            request_payload=suppliers_request_payload,
            response_payload=None,
            http_status=int(upstream_status) if isinstance(upstream_status, int) else None,
            status="FAILED",
            retry_count=retry_count,
            error_message=err_msg,
            duration_ms=sup_duration_ms,
            triggered_by=triggered_by,
        )
        db.add(failed_sup_log)
        db.commit()
        if isinstance(exc, AppError):
            raise
        raise ErpRequestError(
            f"Failed to process or persist Mock ERP supplier data: {exc}",
            details={
                "endpoint": "/erp/v1/suppliers",
                "error_type": type(exc).__name__,
            },
        ) from exc

    return {
        "products_synced": products_synced,
        "products_created": products_created,
        "products_updated": products_updated,
        "suppliers_checked": suppliers_checked,
        "sync_log_ids": sync_log_ids,
        "synced_at": synced_at,
    }
