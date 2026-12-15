"""STEP 8 integration tests for Mock ERP PO auto-sync, UUID idempotency, retry & stock reserve."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Generator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.models.cases import RfqCase, RfqCaseItem
from app.models.enums import CaseStatus
from app.models.master import Customer
from app.models.operations import ErpSyncLog
from app.models.procurement import SupplierQuote, SupplierQuoteItem
from app.models.trade_docs import PurchaseOrder
from app.services.erp_client import ErpClient, get_erp_client


class StatefulMockErpHarness:
    """In-process stateful Mock ERP HTTP simulator matching docs/03_api_specification.md 4.2."""

    def __init__(self) -> None:
        self.inventory: dict[str, dict[str, Any]] = {
            "HP-200": {
                "product_id": 1,
                "part_number": "HP-200",
                "on_hand_qty": 0,
                "reserved_qty": 0,
                "available_qty": 0,
                "avg_purchase_price": None,
            },
            "BV-150": {
                "product_id": 2,
                "part_number": "BV-150",
                "on_hand_qty": 0,
                "reserved_qty": 0,
                "available_qty": 0,
                "avg_purchase_price": None,
            },
            "SG-300": {
                "product_id": 4,
                "part_number": "SG-300",
                "on_hand_qty": 100,
                "reserved_qty": 0,
                "available_qty": 100,
                "avg_purchase_price": "18.00",
            },
        }
        self.purchase_orders_by_key: dict[str, dict[str, Any]] = {}
        self.purchase_prices: list[dict[str, Any]] = []
        self.price_post_call_count: int = 0
        self.fault_rules: dict[str, dict[str, Any]] = {}
        self.recorded_idempotency_keys: list[str] = []
        self.recorded_reserve_keys: list[str | None] = []
        self.recorded_release_keys: list[str | None] = []
        self.malformed_po_201_body: dict[str, Any] | None = None
        self.offline_inventory_reserve: bool = False
        self.reserve_503_once: bool = False
        self.offline_purchase_prices: bool = False
        self._po_seq: int = 0

    def _consume_fault(self, endpoint_key: str) -> dict[str, Any] | None:
        key = " ".join(endpoint_key.strip().split()).upper()
        rule = self.fault_rules.get(key)
        if rule is None or rule["remaining_failures"] <= 0:
            return None
        rule["remaining_failures"] -= 1
        snapshot = dict(rule)
        if rule["remaining_failures"] <= 0:
            del self.fault_rules[key]
        return snapshot

    @staticmethod
    def _payload_hash(body: dict[str, Any]) -> str:
        items = sorted(
            [
                {
                    "part_number": str(i["part_number"]).strip(),
                    "quantity": int(i["quantity"]),
                    "unit_cost": f"{Decimal(str(i['unit_cost'])):.2f}",
                }
                for i in body.get("items", [])
            ],
            key=lambda row: (row["part_number"], row["quantity"], row["unit_cost"]),
        )
        canonical = {
            "currency": body.get("currency", "USD"),
            "erp_supplier_code": str(body.get("erp_supplier_code", "")).strip(),
            "expected_delivery_date": body.get("expected_delivery_date"),
            "external_po_no": str(body.get("external_po_no", "")).strip(),
            "items": items,
            "total_amount": f"{Decimal(str(body.get('total_amount', '0'))):.2f}",
        }
        return hashlib.sha256(
            json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

    def build_client(self) -> ErpClient:
        return ErpClient(
            base_url="http://mock-erp.step8.test:8001",
            api_key="test-step8-erp-key",
            timeout=2.0,
            transport=httpx.MockTransport(self._handle_request),
        )

    def _handle_request(self, request: httpx.Request) -> httpx.Response:
        method = request.method.upper()
        path = request.url.path

        # Admin fault-injection endpoints
        if path == "/erp/v1/admin/fault-injection":
            if method == "GET":
                return httpx.Response(
                    200,
                    json={
                        "simulation_enabled": True,
                        "rules": list(self.fault_rules.values()),
                    },
                )
            if method == "POST":
                body = json.loads(request.content.decode("utf-8"))
                raw_target = body.get("target_endpoint", "POST /erp/v1/purchase-orders")
                key = " ".join(str(raw_target).strip().split()).upper()
                fail_n = int(body.get("fail_next_n", 0))
                if fail_n <= 0:
                    self.fault_rules.pop(key, None)
                else:
                    self.fault_rules[key] = {
                        "target_endpoint": key,
                        "remaining_failures": fail_n,
                        "status_code": int(body.get("status_code", 503)),
                        "delay_seconds": float(body.get("delay_seconds", 0.0)),
                    }
                return httpx.Response(
                    200,
                    json={
                        "simulation_enabled": True,
                        "rules": list(self.fault_rules.values()),
                    },
                )

        # PO Registration with UUID Idempotency-Key + fault injection
        if method == "POST" and path == "/erp/v1/purchase-orders":
            fault = self._consume_fault("POST /erp/v1/purchase-orders")
            if fault is not None:
                code_num = fault["status_code"]
                return httpx.Response(
                    code_num,
                    json={
                        "code": (
                            "ERP_SIMULATED_TIMEOUT"
                            if code_num == 504
                            else "ERP_SIMULATED_UNAVAILABLE"
                        ),
                        "message": f"Simulated Mock ERP failure ({code_num}).",
                    },
                )

            raw_key = request.headers.get("Idempotency-Key")
            if not raw_key:
                return httpx.Response(
                    400,
                    json={"code": "INVALID_UUID", "message": "Missing Idempotency-Key."},
                )
            parsed_uuid = uuid.UUID(raw_key)
            assert str(parsed_uuid) == raw_key.lower()
            self.recorded_idempotency_keys.append(raw_key)
            if self.malformed_po_201_body is not None:
                return httpx.Response(201, json=self.malformed_po_201_body)

            body = json.loads(request.content.decode("utf-8"))
            req_hash = self._payload_hash(body)
            existing = self.purchase_orders_by_key.get(raw_key)
            if existing is not None:
                if existing["request_payload_hash"] == req_hash:
                    return httpx.Response(
                        200,
                        json={
                            "erp_po_id": existing["erp_po_id"],
                            "erp_po_no": existing["erp_po_no"],
                            "external_po_no": existing["external_po_no"],
                            "idempotency_key": raw_key,
                            "status": "REGISTERED",
                            "idempotent_replay": True,
                            "registered_at": "2026-12-14T00:00:00Z",
                        },
                    )
                return httpx.Response(
                    409,
                    json={
                        "code": "IDEMPOTENCY_KEY_CONFLICT",
                        "message": "Idempotency key payload mismatch.",
                    },
                )

            self._po_seq += 1
            erp_po_no = f"ERP-PO-2026-{self._po_seq:04d}"
            record = {
                "erp_po_id": self._po_seq,
                "erp_po_no": erp_po_no,
                "external_po_no": body["external_po_no"],
                "request_payload_hash": req_hash,
                "payload": body,
            }
            self.purchase_orders_by_key[raw_key] = record
            # Mirror Mock ERP: initial PO registration writes 1 price history row per line item.
            for item in body.get("items", []):
                self.purchase_prices.append(
                    {
                        "id": len(self.purchase_prices) + 1,
                        "product_id": 1,
                        "part_number": item["part_number"],
                        "supplier_id": 1,
                        "supplier_code": body["erp_supplier_code"],
                        "supplier_name": "Demo Parts Supplier",
                        "unit_price": f"{Decimal(str(item['unit_cost'])):.2f}",
                        "currency": body.get("currency", "USD"),
                        "effective_date": "2026-12-14",
                        "source_po_id": self._po_seq,
                        "source_erp_po_no": erp_po_no,
                        "created_at": "2026-12-14T00:00:00Z",
                    }
                )
            return httpx.Response(
                201,
                json={
                    "erp_po_id": self._po_seq,
                    "erp_po_no": erp_po_no,
                    "external_po_no": body["external_po_no"],
                    "idempotency_key": raw_key,
                    "status": "REGISTERED",
                    "idempotent_replay": False,
                    "registered_at": "2026-12-14T00:00:00Z",
                },
            )

        # Purchase Price Recording (idempotent by source_erp_po_no, matching Mock ERP)
        if method == "POST" and path == "/erp/v1/purchase-prices":
            self.price_post_call_count += 1
            if self.offline_purchase_prices:
                raise httpx.ConnectError("Simulated Mock ERP purchase price outage")
            body = json.loads(request.content.decode("utf-8"))
            unit_price_str = f"{Decimal(str(body['unit_price'])):.2f}"
            source_erp_po_no = body.get("source_erp_po_no")
            if source_erp_po_no:
                for existing_price in self.purchase_prices:
                    if (
                        existing_price["part_number"] == body["part_number"]
                        and existing_price["supplier_code"] == body["erp_supplier_code"]
                        and existing_price.get("source_erp_po_no") == source_erp_po_no
                        and existing_price["unit_price"] == unit_price_str
                    ):
                        return httpx.Response(200, json=existing_price)

            entry = {
                "id": len(self.purchase_prices) + 1,
                "product_id": 1,
                "part_number": body["part_number"],
                "supplier_id": 1,
                "supplier_code": body["erp_supplier_code"],
                "supplier_name": "Demo Parts Supplier",
                "unit_price": unit_price_str,
                "currency": body.get("currency", "USD"),
                "effective_date": body.get("effective_date") or "2026-12-14",
                "source_po_id": 1 if source_erp_po_no else None,
                "source_erp_po_no": source_erp_po_no,
                "created_at": "2026-12-14T00:00:00Z",
            }
            self.purchase_prices.append(entry)
            return httpx.Response(201, json=entry)

        # Inventory Reserve
        if method == "POST" and path == "/erp/v1/inventory/reserve":
            if self.offline_inventory_reserve:
                raise httpx.ConnectError("Simulated Mock ERP connection refused")
            fault = self._consume_fault("POST /erp/v1/inventory/reserve")
            if fault is not None:
                code_num = fault["status_code"]
                return httpx.Response(
                    code_num,
                    json={
                        "code": (
                            "ERP_SIMULATED_TIMEOUT"
                            if code_num == 504
                            else "ERP_SIMULATED_UNAVAILABLE"
                        ),
                        "message": f"Simulated Mock ERP failure ({code_num}) on inventory reserve.",
                    },
                )
            if self.reserve_503_once:
                self.reserve_503_once = False
                return httpx.Response(
                    503,
                    json={
                        "code": "ERP_SIMULATED_UNAVAILABLE",
                        "message": "Simulated Mock ERP 503 on inventory reserve.",
                    },
                )
            self.recorded_reserve_keys.append(request.headers.get("Idempotency-Key"))
            body = json.loads(request.content.decode("utf-8"))
            items = body.get("items", [])
            for entry in items:
                pn = entry["part_number"]
                qty = int(entry["quantity"])
                inv = self.inventory.get(pn)
                avail = inv["available_qty"] if inv else 0
                if inv is None or avail < qty:
                    return httpx.Response(
                        409,
                        json={
                            "code": "INSUFFICIENT_INVENTORY",
                            "message": (
                                f"Insufficient inventory for '{pn}': "
                                f"requested {qty}, available {avail}."
                            ),
                            "details": {
                                "part_number": pn,
                                "requested_qty": qty,
                                "available_qty": avail,
                            },
                        },
                    )
            updated = []
            for entry in items:
                inv = self.inventory[entry["part_number"]]
                inv["reserved_qty"] += int(entry["quantity"])
                inv["available_qty"] = inv["on_hand_qty"] - inv["reserved_qty"]
                updated.append({**inv, "updated_at": "2026-12-14T00:00:00Z"})
            return httpx.Response(200, json={"items": updated})

        # Inventory Release
        if method == "POST" and path == "/erp/v1/inventory/release":
            if self.offline_inventory_reserve:
                raise httpx.ConnectError("Simulated Mock ERP connection refused")
            self.recorded_release_keys.append(request.headers.get("Idempotency-Key"))
            body = json.loads(request.content.decode("utf-8"))
            updated = []
            for entry in body.get("items", []):
                inv = self.inventory[entry["part_number"]]
                inv["reserved_qty"] = max(0, inv["reserved_qty"] - int(entry["quantity"]))
                inv["available_qty"] = inv["on_hand_qty"] - inv["reserved_qty"]
                updated.append({**inv, "updated_at": "2026-12-14T00:00:00Z"})
            return httpx.Response(200, json={"items": updated})

        # Inventory Read
        if method == "GET" and path.startswith("/erp/v1/inventory/"):
            pn = path.rsplit("/", 1)[-1]
            data = self.inventory.get(
                pn,
                {
                    "product_id": 999,
                    "part_number": pn,
                    "on_hand_qty": 0,
                    "reserved_qty": 0,
                    "available_qty": 0,
                    "avg_purchase_price": None,
                },
            )
            return httpx.Response(200, json=data)

        # Master data read endpoints for PRODUCTS_SYNC retry test
        if method == "GET" and path == "/erp/v1/products":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": 1,
                            "part_number": "HP-200",
                            "product_name": "Hydraulic Pump HP-200",
                            "unit": "EA",
                            "is_active": True,
                        }
                    ],
                    "total": 1,
                },
            )
        if method == "GET" and path == "/erp/v1/suppliers":
            return httpx.Response(200, json={"items": [], "total": 0})

        return httpx.Response(
            404,
            json={"code": "NOT_FOUND", "message": f"Unhandled {method} {path}"},
        )


@pytest.fixture()
def step8_env(
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, StatefulMockErpHarness], None, None]:
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "step8_uploads"))
    monkeypatch.setenv("ERP_SIMULATION_ENABLED", "true")
    get_settings.cache_clear()

    harness = StatefulMockErpHarness()
    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_erp_client] = harness.build_client

    try:
        with TestClient(app) as tc:
            yield tc, harness
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def _create_ordered_procurement_case(
    tc: TestClient,
    db_session: Session,
    headers: dict[str, str],
) -> int:
    """Create a case with HP-200 & BV-150 (PROCUREMENT), approve quotation, and confirm order."""
    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )
    case_res = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [
                {"raw_part_number": "HP-200", "quantity": 10},
                {"raw_part_number": "BV-150", "quantity": 20},
            ],
        },
    )
    assert case_res.status_code == 201, case_res.text
    case_id = case_res.json()["id"]

    inv_res = tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=headers)
    assert inv_res.status_code == 200

    # Set confirmed procurement costs directly via DB to keep test focused on STEP 8 ERP sync.
    case_items = list(
        db_session.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case_id)
            .order_by(RfqCaseItem.line_no.asc())
        ).scalars()
    )
    case_items[0].confirmed_unit_cost = Decimal("200.00")
    case_items[0].selected_supplier_id = 1
    case_items[1].confirmed_unit_cost = Decimal("52.00")
    case_items[1].selected_supplier_id = 1
    case_row = db_session.execute(select(RfqCase).where(RfqCase.id == case_id)).scalar_one()
    case_row.status = CaseStatus.WAITING_SUPPLIER_QUOTES
    case_row.selected_supplier_id = 1
    db_session.add_all([case_row, *case_items])
    db_session.commit()

    quo_res = tc.post("/api/v1/quotations", headers=headers, json={"case_id": case_id})
    assert quo_res.status_code == 201, quo_res.text
    quo_id = quo_res.json()["id"]

    app_res = tc.post(f"/api/v1/quotations/{quo_id}/approve", headers=headers, json={})
    assert app_res.status_code == 200, app_res.text

    ord_res = tc.post(f"/api/v1/cases/{case_id}/confirm-order", headers=headers)
    assert ord_res.status_code == 200, ord_res.text
    return case_id


def test_po_auto_sync_happy_path_and_price_history(
    step8_env: tuple[TestClient, StatefulMockErpHarness],
    db_session: Session,
    staff_token: str,
) -> None:
    """Creating a PO with healthy Mock ERP immediately syncs PO and records line prices."""
    tc, harness = step8_env
    headers = {"Authorization": f"Bearer {staff_token}"}
    case_id = _create_ordered_procurement_case(tc, db_session, headers)

    po_res = tc.post(
        "/api/v1/purchase-orders",
        headers=headers,
        json={"case_id": case_id, "expected_delivery_date": "2027-01-10"},
    )
    assert po_res.status_code == 201, po_res.text
    po_body = po_res.json()
    assert po_body["status"] == "ERP_SYNCED"
    assert po_body["erp_po_no"] == "ERP-PO-2026-0001"
    assert po_body["erp_synced_at"] is not None
    assert po_body["erp_error_message"] is None
    assert po_body["purchase_price_recorded_to_erp"] is True
    assert len(harness.purchase_orders_by_key) == 1
    assert len(harness.purchase_prices) == 2

    price_logs = list(
        db_session.execute(
            select(ErpSyncLog).where(
                ErpSyncLog.sync_type == "PRICE_HISTORY_UPDATE",
                ErpSyncLog.entity_id == po_body["id"],
            )
        ).scalars()
    )
    assert len(price_logs) == 2
    assert all(log.status == "SUCCESS" for log in price_logs)


def test_fault_injection_then_retry_via_sync_log_and_idempotent_replay(
    step8_env: tuple[TestClient, StatefulMockErpHarness],
    db_session: Session,
    staff_token: str,
    manager_token: str,
) -> None:
    """Full resilience flow: MANAGER-only 503 fault -> ERP_SYNC_FAILED -> retry (same UUID)."""
    tc, harness = step8_env
    headers = {"Authorization": f"Bearer {staff_token}"}
    mgr_headers = {"Authorization": f"Bearer {manager_token}"}
    case_id = _create_ordered_procurement_case(tc, db_session, headers)

    # 0. RBAC check: STAFF cannot POST /api/v1/erp/simulate-failure (403), but GET is 200
    staff_get_sim = tc.get("/api/v1/erp/simulate-failure", headers=headers)
    assert staff_get_sim.status_code == 200
    staff_post_sim = tc.post(
        "/api/v1/erp/simulate-failure",
        headers=headers,
        json={
            "target_endpoint": "POST /erp/v1/purchase-orders",
            "fail_next_n": 1,
            "status_code": 503,
        },
    )
    assert staff_post_sim.status_code == 403
    assert staff_post_sim.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # 1. MANAGER arms 1-time 503 fault via backend proxy -> 200 OK
    arm = tc.post(
        "/api/v1/erp/simulate-failure",
        headers=mgr_headers,
        json={
            "target_endpoint": "POST /erp/v1/purchase-orders",
            "fail_next_n": 1,
            "status_code": 503,
            "delay_seconds": 0.0,
        },
    )
    assert arm.status_code == 200, arm.text
    assert arm.json()["simulation_enabled"] is True
    assert arm.json()["rules"][0]["remaining_failures"] == 1

    # Verify GET proxy shows armed rule (accessible by STAFF for /system dashboard)
    status_get = tc.get("/api/v1/erp/simulate-failure", headers=headers)
    assert status_get.status_code == 200
    assert len(status_get.json()["rules"]) == 1

    # 2. Create PO -> auto-sync hits 503 -> returns 201 cleanly with status ERP_SYNC_FAILED
    po_res = tc.post(
        "/api/v1/purchase-orders",
        headers=headers,
        json={"case_id": case_id, "expected_delivery_date": "2027-01-15"},
    )
    assert po_res.status_code == 201, po_res.text
    po_body = po_res.json()
    po_id = po_body["id"]
    idem_key = po_body["idempotency_key"]
    assert po_body["status"] == "ERP_SYNC_FAILED"
    assert po_body["erp_po_no"] is None
    assert po_body["erp_error_message"] is not None
    assert po_body["purchase_price_recorded_to_erp"] is False
    assert len(harness.purchase_orders_by_key) == 0

    # Verify GET /api/v1/cases/{case_id} also surfaces real erp_error_message on failed PO!
    case_detail_failed = tc.get(f"/api/v1/cases/{case_id}", headers=headers).json()
    assert len(case_detail_failed["purchase_orders"]) == 1
    assert case_detail_failed["purchase_orders"][0]["status"] == "ERP_SYNC_FAILED"
    assert case_detail_failed["purchase_orders"][0]["erp_error_message"] is not None
    assert case_detail_failed["purchase_orders"][0]["purchase_price_recorded_to_erp"] is False

    # Locate the FAILED PO_REGISTER sync log
    logs_res = tc.get(
        "/api/v1/erp/sync-logs",
        headers=headers,
        params={"sync_type": "PO_REGISTER", "status": "FAILED"},
    )
    assert logs_res.status_code == 200
    failed_logs = logs_res.json()["items"]
    assert len(failed_logs) == 1
    failed_log_id = failed_logs[0]["id"]
    assert failed_logs[0]["idempotency_key"] == idem_key
    assert failed_logs[0]["http_status"] == 503
    assert failed_logs[0]["retry_count"] == 0

    # 3. Retry via sync-logs/{id}/retry -> SAME UUID -> ERP_SYNCED + prices recorded!
    retry_res = tc.post(f"/api/v1/erp/sync-logs/{failed_log_id}/retry", headers=headers)
    assert retry_res.status_code == 200, retry_res.text
    retry_body = retry_res.json()
    assert retry_body["retried_log_id"] == failed_log_id
    assert retry_body["status"] == "SUCCESS"
    assert retry_body["idempotency_key"] == idem_key
    assert retry_body["retry_count"] == 1
    assert retry_body["erp_po_no"] == "ERP-PO-2026-0001"
    assert retry_body["idempotent_replay"] is False

    # Verify PO detail AND case detail now show ERP_SYNCED & purchase_price_recorded_to_erp == True
    po_detail = tc.get(f"/api/v1/purchase-orders/{po_id}", headers=headers).json()
    assert po_detail["status"] == "ERP_SYNCED"
    assert po_detail["erp_po_no"] == "ERP-PO-2026-0001"
    assert po_detail["erp_synced_at"] is not None
    assert po_detail["erp_error_message"] is None
    assert po_detail["purchase_price_recorded_to_erp"] is True
    assert len(harness.purchase_orders_by_key) == 1
    assert len(harness.purchase_prices) == 2  # Exactly 1 per PO line item (zero duplicates!)

    case_detail_synced = tc.get(f"/api/v1/cases/{case_id}", headers=headers).json()
    assert case_detail_synced["purchase_orders"][0]["status"] == "ERP_SYNCED"
    assert case_detail_synced["purchase_orders"][0]["erp_error_message"] is None
    assert case_detail_synced["purchase_orders"][0]["purchase_price_recorded_to_erp"] is True

    # 4. Manual replay via /purchase-orders/{id}/sync-erp -> idempotent_replay == True!
    price_calls_before_replay = harness.price_post_call_count
    replay_res = tc.post(f"/api/v1/purchase-orders/{po_id}/sync-erp", headers=headers)
    assert replay_res.status_code == 200, replay_res.text
    replay_body = replay_res.json()
    assert replay_body["status"] == "ERP_SYNCED"
    assert replay_body["idempotency_key"] == idem_key
    assert replay_body["erp_po_no"] == "ERP-PO-2026-0001"
    assert replay_body["idempotent_replay"] is True
    assert replay_body["retry_count"] == 2
    assert replay_body["purchase_price_recorded_to_erp"] is True
    assert len(harness.purchase_orders_by_key) == 1
    assert len(harness.purchase_prices) == 2  # Still exactly 1 per PO line item!
    assert harness.price_post_call_count == price_calls_before_replay  # Skipped on replay!
    assert harness.recorded_idempotency_keys == [idem_key, idem_key]

    # Retrying a SUCCESS log is blocked with 409 SYNC_LOG_NOT_FAILED
    bad_retry = tc.post(
        f"/api/v1/erp/sync-logs/{retry_body['new_log_id']}/retry",
        headers=headers,
    )
    assert bad_retry.status_code == 409
    assert bad_retry.json()["code"] == "SYNC_LOG_NOT_FAILED"


def test_po_manual_sync_erp_recovers_failed_po_and_blocks_cancelled(
    step8_env: tuple[TestClient, StatefulMockErpHarness],
    db_session: Session,
    staff_token: str,
    manager_token: str,
) -> None:
    """Verify POST /purchase-orders/{id}/sync-erp recovers ERP_SYNC_FAILED and blocks CANCELLED."""
    tc, harness = step8_env
    headers = {"Authorization": f"Bearer {staff_token}"}
    mgr_headers = {"Authorization": f"Bearer {manager_token}"}
    case_id = _create_ordered_procurement_case(tc, db_session, headers)

    # Arm 1-time 503 failure (MANAGER only)
    arm_res = tc.post(
        "/api/v1/erp/simulate-failure",
        headers=mgr_headers,
        json={
            "target_endpoint": "POST /erp/v1/purchase-orders",
            "fail_next_n": 1,
            "status_code": 503,
        },
    )
    assert arm_res.status_code == 200, arm_res.text
    po_body = tc.post("/api/v1/purchase-orders", headers=headers, json={"case_id": case_id}).json()
    assert po_body["status"] == "ERP_SYNC_FAILED"
    po_id = po_body["id"]
    idem_key = po_body["idempotency_key"]

    # Recover via POST /purchase-orders/{po_id}/sync-erp
    sync_res = tc.post(f"/api/v1/purchase-orders/{po_id}/sync-erp", headers=headers)
    assert sync_res.status_code == 200, sync_res.text
    sync_body = sync_res.json()
    assert sync_body["status"] == "ERP_SYNCED"
    assert sync_body["idempotency_key"] == idem_key
    assert sync_body["retry_count"] == 1
    assert sync_body["idempotent_replay"] is False
    assert sync_body["purchase_price_recorded_to_erp"] is True
    assert len(harness.purchase_orders_by_key) == 1

    # Cancelled PO cannot be synced -> 409 PO_CANCELLED
    po_row = db_session.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id)).scalar_one()
    po_row.status = "CANCELLED"
    db_session.add(po_row)
    db_session.commit()

    cancelled_res = tc.post(f"/api/v1/purchase-orders/{po_id}/sync-erp", headers=headers)
    assert cancelled_res.status_code == 409
    assert cancelled_res.json()["code"] == "PO_CANCELLED"


def test_confirm_case_order_reserves_inventory_and_enforces_409_insufficient(
    step8_env: tuple[TestClient, StatefulMockErpHarness],
    db_session: Session,
    staff_token: str,
) -> None:
    """Verify confirm_case_order reserves INVENTORY items in Mock ERP and logs INVENTORY_CHECK."""
    tc, harness = step8_env
    headers = {"Authorization": f"Bearer {staff_token}"}
    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    def _prepare_approved_inventory_case(qty: int) -> int:
        c = tc.post(
            "/api/v1/cases",
            headers=headers,
            json={
                "customer_id": customer.id,
                "incoterms": "FOB Busan",
                "port_of_discharge": "Singapore",
                "items": [{"raw_part_number": "SG-300", "quantity": qty}],
            },
        )
        assert c.status_code == 201
        cid = c.json()["id"]
        assert tc.post(f"/api/v1/cases/{cid}/check-inventory", headers=headers).status_code == 200
        q = tc.post("/api/v1/quotations", headers=headers, json={"case_id": cid})
        assert q.status_code == 201, q.text
        qid = q.json()["id"]
        app_res = tc.post(f"/api/v1/quotations/{qid}/approve", headers=headers, json={})
        assert app_res.status_code == 200
        return cid

    # 1. Confirm order for 25 EA of SG-300 -> reserves 25, available drops 100 -> 75
    case1_id = _prepare_approved_inventory_case(25)
    ord1 = tc.post(f"/api/v1/cases/{case1_id}/confirm-order", headers=headers)
    assert ord1.status_code == 200, ord1.text
    assert ord1.json()["status"] == "ORDERED"
    assert harness.inventory["SG-300"]["reserved_qty"] == 25
    assert harness.inventory["SG-300"]["available_qty"] == 75

    inv_log = db_session.execute(
        select(ErpSyncLog).where(
            ErpSyncLog.sync_type == "INVENTORY_CHECK",
            ErpSyncLog.direction == "PUSH",
            ErpSyncLog.entity_type == "RFQ_CASE",
            ErpSyncLog.entity_id == case1_id,
        )
    ).scalar_one()
    assert inv_log.status == "SUCCESS"
    assert inv_log.http_status == 200

    # 1b. Cancelling the ORDERED inventory case releases the reserved 25 EA back to 100!
    cancel1 = tc.post(
        f"/api/v1/cases/{case1_id}/cancel",
        headers=headers,
        json={"cancel_reason": "Customer cancelled order"},
    )
    assert cancel1.status_code == 200, cancel1.text
    assert cancel1.json()["status"] == "CANCELLED"
    assert harness.inventory["SG-300"]["reserved_qty"] == 0
    assert harness.inventory["SG-300"]["available_qty"] == 100

    release_logs = list(
        db_session.execute(
            select(ErpSyncLog)
            .where(
                ErpSyncLog.sync_type == "INVENTORY_CHECK",
                ErpSyncLog.direction == "PUSH",
                ErpSyncLog.entity_type == "RFQ_CASE",
                ErpSyncLog.entity_id == case1_id,
            )
            .order_by(ErpSyncLog.id.asc())
        ).scalars()
    )
    assert len(release_logs) == 2
    assert release_logs[1].status == "SUCCESS"
    assert release_logs[1].request_payload is not None
    assert release_logs[1].request_payload.get("action") == "RELEASE"

    # 2. Second case approved when 100 avail, then stock shrinks to 10 -> 409 INSUFFICIENT_INVENTORY
    case2_id = _prepare_approved_inventory_case(40)
    harness.inventory["SG-300"]["reserved_qty"] = 90
    harness.inventory["SG-300"]["available_qty"] = 10

    ord2 = tc.post(f"/api/v1/cases/{case2_id}/confirm-order", headers=headers)
    assert ord2.status_code == 409
    ord2_body = ord2.json()
    assert ord2_body["code"] == "INSUFFICIENT_INVENTORY"
    assert "recovery_guidance" in ord2_body["details"]
    assert "check-inventory" in ord2_body["details"]["recovery_guidance"]

    # Case 2 MUST remain APPROVED and log FAILED INVENTORY_CHECK
    case2 = db_session.execute(select(RfqCase).where(RfqCase.id == case2_id)).scalar_one()
    assert case2.status == CaseStatus.APPROVED

    # 3. Fail-closed on ConnectError: returns 503 ERP_UNAVAILABLE and keeps case APPROVED!
    harness.offline_inventory_reserve = True
    ord2_offline = tc.post(f"/api/v1/cases/{case2_id}/confirm-order", headers=headers)
    assert ord2_offline.status_code == 503
    assert ord2_offline.json()["code"] == "ERP_UNAVAILABLE"
    assert ord2_offline.json()["details"]["case_id"] == case2_id
    db_session.refresh(case2)
    assert case2.status == CaseStatus.APPROVED

    # 3b. Fail-closed on Mock ERP 503: returns 503 ERP_UNAVAILABLE and keeps case APPROVED!
    harness.offline_inventory_reserve = False
    harness.reserve_503_once = True
    ord2_503 = tc.post(f"/api/v1/cases/{case2_id}/confirm-order", headers=headers)
    assert ord2_503.status_code == 503
    assert ord2_503.json()["code"] == "ERP_UNAVAILABLE"
    db_session.refresh(case2)
    assert case2.status == CaseStatus.APPROVED

    failed_inv_logs = list(
        db_session.execute(
            select(ErpSyncLog).where(
                ErpSyncLog.sync_type == "INVENTORY_CHECK",
                ErpSyncLog.entity_type == "RFQ_CASE",
                ErpSyncLog.entity_id == case2_id,
                ErpSyncLog.status == "FAILED",
            )
        ).scalars()
    )
    assert len(failed_inv_logs) == 3  # 409 + ConnectError + 503

    # 4. A 0-INVENTORY (all-PROCUREMENT) case still confirms APPROVED -> ORDERED even when offline
    harness.offline_inventory_reserve = True
    proc_case_id = _create_ordered_procurement_case(tc, db_session, headers)
    proc_case = db_session.execute(select(RfqCase).where(RfqCase.id == proc_case_id)).scalar_one()
    assert proc_case.status == CaseStatus.ORDERED


def test_supplier_selection_does_not_record_price_history_until_po_erp_sync(
    step8_env: tuple[TestClient, StatefulMockErpHarness],
    db_session: Session,
    staff_token: str,
) -> None:
    """Supplier selection writes 0 ERP price history rows; only PO ERP_SYNCED records them."""
    tc, harness = step8_env
    headers = {"Authorization": f"Bearer {staff_token}"}
    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    c = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [{"raw_part_number": "HP-200", "quantity": 10}],
        },
    )
    assert c.status_code == 201
    cid = c.json()["id"]
    assert tc.post(f"/api/v1/cases/{cid}/check-inventory", headers=headers).status_code == 200
    case_row = db_session.execute(select(RfqCase).where(RfqCase.id == cid)).scalar_one()
    case_item = db_session.execute(
        select(RfqCaseItem).where(RfqCaseItem.case_id == cid)
    ).scalar_one()
    case_row.status = CaseStatus.WAITING_SUPPLIER_QUOTES
    db_session.add(case_row)
    sq = SupplierQuote(
        case_id=cid,
        erp_supplier_id=1,
        erp_supplier_code="SUP-001",
        supplier_name="Demo Parts Supplier",
        currency="USD",
        total_amount=Decimal("2000.00"),
        lead_time_days=21,
        is_complete_quote=True,
    )
    db_session.add(sq)
    db_session.flush()
    db_session.add(
        SupplierQuoteItem(
            supplier_quote_id=sq.id,
            case_item_id=case_item.id,
            product_cache_id=case_item.product_cache_id,
            quantity=10,
            unit_price=Decimal("200.00"),
            line_total=Decimal("2000.00"),
            quoted_origin="Japan",
        )
    )
    db_session.commit()

    # 1. Quote selection MUST NOT write to Mock ERP purchase price history
    sel = tc.post(
        f"/api/v1/cases/{cid}/supplier-quotes/select",
        headers=headers,
        json={"selection_mode": "SINGLE", "supplier_quote_id": sq.id},
    )
    assert sel.status_code == 200, sel.text
    assert sel.json()["purchase_price_recorded_to_erp"] is False
    assert len(harness.purchase_prices) == 0
    assert harness.price_post_call_count == 0

    # 2. Progress to PO creation -> ERP_SYNCED records exactly 1 price history row per PO line
    quo_res = tc.post("/api/v1/quotations", headers=headers, json={"case_id": cid})
    assert quo_res.status_code == 201, quo_res.text
    quo_id = quo_res.json()["id"]
    app_res = tc.post(f"/api/v1/quotations/{quo_id}/approve", headers=headers, json={})
    assert app_res.status_code == 200
    assert tc.post(f"/api/v1/cases/{cid}/confirm-order", headers=headers).status_code == 200

    po_res = tc.post("/api/v1/purchase-orders", headers=headers, json={"case_id": cid})
    assert po_res.status_code == 201, po_res.text
    po_body = po_res.json()
    assert po_body["status"] == "ERP_SYNCED"
    assert po_body["purchase_price_recorded_to_erp"] is True
    assert len(harness.purchase_prices) == 1
    assert harness.purchase_prices[0]["part_number"] == "HP-200"
    assert harness.purchase_prices[0]["unit_price"] == "200.00"


def test_retry_master_and_price_history_logs_and_simulation_disabled_403(
    step8_env: tuple[TestClient, StatefulMockErpHarness],
    db_session: Session,
    staff_token: str,
    manager_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify retry dispatch for PRICE_HISTORY_UPDATE & PRODUCTS_SYNC, plus 403 when disabled."""
    tc, harness = step8_env
    headers = {"Authorization": f"Bearer {staff_token}"}
    mgr_headers = {"Authorization": f"Bearer {manager_token}"}

    # Seed FAILED PRICE_HISTORY_UPDATE log and retry
    price_fail = ErpSyncLog(
        sync_type="PRICE_HISTORY_UPDATE",
        direction="PUSH",
        entity_type="PURCHASE_ORDER",
        entity_id=99,
        request_payload={
            "part_number": "HP-200",
            "erp_supplier_code": "SUP-001",
            "unit_price": "195.00",
            "currency": "USD",
        },
        http_status=503,
        status="FAILED",
        retry_count=0,
        error_message="Simulated outage",
    )
    master_fail = ErpSyncLog(
        sync_type="PRODUCTS_SYNC",
        direction="PULL",
        entity_type="PRODUCT",
        http_status=503,
        status="FAILED",
        retry_count=0,
        error_message="Simulated outage",
    )
    db_session.add_all([price_fail, master_fail])
    db_session.commit()
    db_session.refresh(price_fail)
    db_session.refresh(master_fail)

    res_price = tc.post(f"/api/v1/erp/sync-logs/{price_fail.id}/retry", headers=headers)
    assert res_price.status_code == 200, res_price.text
    assert res_price.json()["status"] == "SUCCESS"
    assert res_price.json()["retry_count"] == 1
    assert len(harness.purchase_prices) == 1
    assert harness.purchase_prices[0]["unit_price"] == "195.00"

    res_master = tc.post(f"/api/v1/erp/sync-logs/{master_fail.id}/retry", headers=headers)
    assert res_master.status_code == 200, res_master.text
    assert res_master.json()["status"] == "SUCCESS"
    assert res_master.json()["retry_count"] == 1
    new_master_log = db_session.execute(
        select(ErpSyncLog).where(ErpSyncLog.id == res_master.json()["new_log_id"])
    ).scalar_one()
    assert new_master_log.retry_count == 1

    # Disable ERP_SIMULATION_ENABLED -> 403 SIMULATION_DISABLED
    monkeypatch.setenv("ERP_SIMULATION_ENABLED", "false")
    get_settings.cache_clear()
    try:
        dis_get = tc.get("/api/v1/erp/simulate-failure", headers=headers)
        assert dis_get.status_code == 403
        assert dis_get.json()["code"] == "SIMULATION_DISABLED"

        dis_post = tc.post(
            "/api/v1/erp/simulate-failure",
            headers=mgr_headers,
            json={"target_endpoint": "POST /erp/v1/purchase-orders", "fail_next_n": 1},
        )
        assert dis_post.status_code == 403
        assert dis_post.json()["code"] == "SIMULATION_DISABLED"
    finally:
        monkeypatch.setenv("ERP_SIMULATION_ENABLED", "true")
        get_settings.cache_clear()


def test_simulate_failure_supports_inventory_reserve_and_rejects_unsupported_endpoint_422(
    step8_env: tuple[TestClient, StatefulMockErpHarness],
    db_session: Session,
    staff_token: str,
    manager_token: str,
) -> None:
    """Verify /erp/simulate-failure supports inventory/reserve and rejects unknown endpoints 422."""
    tc, harness = step8_env
    headers = {"Authorization": f"Bearer {staff_token}"}
    mgr_headers = {"Authorization": f"Bearer {manager_token}"}

    # 1. Unsupported endpoints -> 422 UNSUPPORTED_FAULT_ENDPOINT
    for bad_endpoint in ("GET /erp/v1/products", "POST /erp/v1/unknown"):
        bad_res = tc.post(
            "/api/v1/erp/simulate-failure",
            headers=mgr_headers,
            json={"target_endpoint": bad_endpoint, "fail_next_n": 1, "status_code": 503},
        )
        assert bad_res.status_code == 422, bad_res.text
        bad_body = bad_res.json()
        assert bad_body["code"] == "UNSUPPORTED_FAULT_ENDPOINT"
        assert set(bad_body["details"]["supported_endpoints"]) == {
            "POST /ERP/V1/INVENTORY/RESERVE",
            "POST /ERP/V1/PURCHASE-ORDERS",
        }

    # 2. Arm 1-time 503 on POST /erp/v1/inventory/reserve -> confirm-order fails closed (503)
    arm_res = tc.post(
        "/api/v1/erp/simulate-failure",
        headers=mgr_headers,
        json={
            "target_endpoint": "  post  /erp/v1/inventory/reserve ",
            "fail_next_n": 1,
            "status_code": 503,
        },
    )
    assert arm_res.status_code == 200, arm_res.text
    assert arm_res.json()["rules"][0]["target_endpoint"] == "POST /ERP/V1/INVENTORY/RESERVE"

    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )
    case_res = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [{"raw_part_number": "SG-300", "quantity": 10}],
        },
    )
    assert case_res.status_code == 201
    cid = case_res.json()["id"]
    assert tc.post(f"/api/v1/cases/{cid}/check-inventory", headers=headers).status_code == 200
    quo_res = tc.post("/api/v1/quotations", headers=headers, json={"case_id": cid})
    assert quo_res.status_code == 201
    qid = quo_res.json()["id"]
    assert tc.post(f"/api/v1/quotations/{qid}/approve", headers=headers, json={}).status_code == 200

    # First confirm-order hits configured 503 fault -> 503 ERP_UNAVAILABLE, case stays APPROVED
    fail_ord = tc.post(f"/api/v1/cases/{cid}/confirm-order", headers=headers)
    assert fail_ord.status_code == 503
    assert fail_ord.json()["code"] == "ERP_UNAVAILABLE"
    assert harness.inventory["SG-300"]["reserved_qty"] == 0

    # Second confirm-order succeeds and reserves 10 EA
    ok_ord = tc.post(f"/api/v1/cases/{cid}/confirm-order", headers=headers)
    assert ok_ord.status_code == 200, ok_ord.text
    assert ok_ord.json()["status"] == "ORDERED"
    assert harness.inventory["SG-300"]["reserved_qty"] == 10


def test_h3_confirm_order_and_cancel_send_same_deterministic_inventory_idempotency_key(
    step8_env: tuple[TestClient, StatefulMockErpHarness],
    db_session: Session,
    staff_token: str,
) -> None:
    """H3: confirm-order and cancel forward identical deterministic UUIDv5 Idempotency-Key."""
    tc, harness = step8_env
    headers = {"Authorization": f"Bearer {staff_token}"}
    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    c = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [{"raw_part_number": "SG-300", "quantity": 12}],
        },
    )
    assert c.status_code == 201
    case_id = c.json()["id"]
    case_no = c.json()["case_no"]
    expected_key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"tradeflow:inventory-reserve:{case_no}"))

    assert tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=headers).status_code == 200
    quo = tc.post("/api/v1/quotations", headers=headers, json={"case_id": case_id})
    assert quo.status_code == 201
    assert (
        tc.post(f"/api/v1/quotations/{quo.json()['id']}/approve", headers=headers, json={})
        .status_code
        == 200
    )

    ord_res = tc.post(f"/api/v1/cases/{case_id}/confirm-order", headers=headers)
    assert ord_res.status_code == 200, ord_res.text
    assert harness.recorded_reserve_keys[-1] == expected_key

    cancel_res = tc.post(
        f"/api/v1/cases/{case_id}/cancel",
        headers=headers,
        json={"cancel_reason": "Testing scoped release key"},
    )
    assert cancel_res.status_code == 200, cancel_res.text
    assert harness.recorded_release_keys[-1] == expected_key


def test_m5_malformed_201_po_response_fails_sync_and_never_marks_erp_synced(
    step8_env: tuple[TestClient, StatefulMockErpHarness],
    db_session: Session,
    staff_token: str,
) -> None:
    """M5: Malformed ERP 201 PO response (missing erp_po_no / mismatched external_po_no) fails."""
    from app.services.erp_client import ErpUpstreamError

    tc, harness = step8_env
    headers = {"Authorization": f"Bearer {staff_token}"}

    # 1. Direct register_purchase_order checks mandatory fields -> 502 ERP_INVALID_RESPONSE
    client = harness.build_client()
    base_payload = {
        "external_po_no": "PO-2026-M5-001",
        "erp_supplier_code": "SUP-001",
        "currency": "USD",
        "total_amount": "200.00",
        "items": [{"part_number": "HP-200", "quantity": 1, "unit_cost": "200.00"}],
    }
    for bad_body in (
        {"erp_po_id": 10},  # missing erp_po_no
        {"erp_po_no": "   ", "erp_po_id": 10},  # blank erp_po_no
        {"erp_po_no": "ERP-PO-2026-9999"},  # missing erp_po_id / id
        {"erp_po_no": "ERP-PO-2026-9999", "erp_po_id": "abc"},  # non-numeric string
        {"erp_po_no": "ERP-PO-2026-9999", "erp_po_id": "-1"},  # negative numeric string
        {"erp_po_no": "ERP-PO-2026-9999", "erp_po_id": True},  # boolean
        {"erp_po_no": "ERP-PO-2026-9999", "erp_po_id": 0},  # zero int
        {"erp_po_no": "ERP-PO-2026-9999", "erp_po_id": "0"},  # zero string
        {"erp_po_no": "ERP-PO-2026-9999", "erp_po_id": "²"},  # non-ASCII unicode digit
        {
            "erp_po_no": "ERP-PO-2026-9999",
            "erp_po_id": 10,
            "external_po_no": "PO-2026-WRONG",
        },  # mismatched external_po_no
    ):
        harness.malformed_po_201_body = bad_body
        with pytest.raises(ErpUpstreamError) as exc_info:
            client.register_purchase_order(base_payload, idempotency_key=str(uuid.uuid4()))
        assert exc_info.value.code == "ERP_INVALID_RESPONSE"
        assert exc_info.value.status_code == 502

    # 2. Full POST /api/v1/purchase-orders with missing erp_po_no -> ERP_SYNC_FAILED + FAILED log
    harness.malformed_po_201_body = {"erp_po_id": 77}
    case_id = _create_ordered_procurement_case(tc, db_session, headers)
    po_res = tc.post("/api/v1/purchase-orders", headers=headers, json={"case_id": case_id})
    assert po_res.status_code == 201, po_res.text
    po_body = po_res.json()
    assert po_body["status"] == "ERP_SYNC_FAILED"
    assert po_body["erp_po_no"] is None
    assert po_body["purchase_price_recorded_to_erp"] is False
    assert len(harness.purchase_prices) == 0

    failed_log = db_session.execute(
        select(ErpSyncLog).where(
            ErpSyncLog.sync_type == "PO_REGISTER",
            ErpSyncLog.entity_id == po_body["id"],
        )
    ).scalar_one()
    assert failed_log.status == "FAILED"
    assert failed_log.error_message is not None
    assert "erp_po_no" in failed_log.error_message

