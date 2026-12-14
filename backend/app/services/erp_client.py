"""HTTP client and master data synchronization service for Mock ERP."""

from __future__ import annotations

import time
from datetime import UTC, datetime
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

    def sync_master_data(
        self,
        db: Session,
        triggered_by: int | None = None,
    ) -> dict[str, Any]:
        """Synchronize products and suppliers from Mock ERP while preserving product_trade_meta."""
        return sync_master_data(db=db, triggered_by=triggered_by, erp_client=self)


def get_erp_client() -> ErpClient:
    """FastAPI dependency returning a configured Mock ERP client."""
    return ErpClient()


def sync_master_data(
    db: Session,
    triggered_by: int | None = None,
    erp_client: ErpClient | None = None,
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
            retry_count=0,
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
            retry_count=0,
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
            retry_count=0,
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
            retry_count=0,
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
            retry_count=0,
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
