"""Unit tests for STEP 3: Customers, Products/Trade Meta, ERP Client/Sync, and Settings."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import get_db
from app.main import create_app
from app.models.cases import RfqCase
from app.models.master import Customer, ProductCache, ProductTradeMeta, User
from app.models.operations import ErpSyncLog
from app.services.erp_client import ErpClient, get_erp_client

MOCK_ERP_PRODUCTS: list[dict[str, Any]] = [
    {
        "id": 1,
        "part_number": "HP-200",
        "product_name": "Hydraulic Pump HP-200 (ERP Updated)",
        "spec": "200 bar marine axial piston pump",
        "category": "Hydraulic System",
        "unit": "EA",
        "manufacturer": "Kagawa Marine Machinery",
        "is_active": True,
        "updated_at": "2026-12-14T00:00:00Z",
    },
    {
        "id": 2,
        "part_number": "BV-150",
        "product_name": "Ball Valve BV-150",
        "spec": "DN150 PN16 SUS316",
        "category": "Valves & Piping",
        "unit": "EA",
        "manufacturer": "Hanbit Valve Co.",
        "is_active": True,
        "updated_at": "2026-12-14T00:00:00Z",
    },
    {
        "id": 5,
        "part_number": "MP-900",
        "product_name": "Marine Pressure Sensor MP-900",
        "spec": "4-20mA pressure transmitter",
        "category": "Sensors & Instruments",
        "unit": "EA",
        "manufacturer": "Rhine Marine Instruments",
        "is_active": True,
        "updated_at": "2026-12-14T00:00:00Z",
    },
    {
        "id": 6,
        "part_number": "FP-450",
        "product_name": "Fuel Transfer Pump FP-450",
        "spec": "Marine diesel transfer gear pump",
        "category": "Fuel System",
        "unit": "SET",
        "manufacturer": "Busan Marine Pump",
        "is_active": True,
        "updated_at": "2026-12-14T00:00:00Z",
    },
]

MOCK_ERP_SUPPLIERS: list[dict[str, Any]] = [
    {
        "id": 1,
        "supplier_code": "SUP-001",
        "supplier_name": "Demo Parts Supplier",
        "country": "Republic of Korea",
        "contact_email": "sales@demoparts.example",
        "default_lead_time_days": 21,
        "is_active": True,
        "lead_time_days": 21,
        "last_quoted_price": "200.00",
        "is_preferred": True,
        "product_count": 3,
    },
    {
        "id": 2,
        "supplier_code": "SUP-002",
        "supplier_name": "Sample Marine Supply",
        "country": "Republic of Korea",
        "contact_email": "quotes@samplemarine.example",
        "default_lead_time_days": 35,
        "is_active": True,
        "lead_time_days": 35,
        "last_quoted_price": "205.00",
        "is_preferred": False,
        "product_count": 3,
    },
]

SUPPLIERS_BY_PART: dict[str, list[dict[str, Any]]] = {
    "HP-200": MOCK_ERP_SUPPLIERS,
    "BV-150": MOCK_ERP_SUPPLIERS,
    "HP-200A-KIT": [MOCK_ERP_SUPPLIERS[1]],
    "SG-300": [MOCK_ERP_SUPPLIERS[0]],
    "MP-900": [],
    "FP-450": [],
}

MOCK_ERP_PRICES: list[dict[str, Any]] = [
    {
        "id": 1,
        "product_id": 1,
        "part_number": "HP-200",
        "supplier_id": 1,
        "supplier_code": "SUP-001",
        "supplier_name": "Demo Parts Supplier",
        "unit_price": "200.00",
        "currency": "USD",
        "effective_date": "2026-11-01",
        "source_po_id": None,
        "created_at": "2026-11-01T00:00:00Z",
    }
]


def _make_mock_erp_client(
    *,
    fail_mode: str | None = None,
    products_override: list[dict[str, Any]] | None = None,
) -> ErpClient:
    products = products_override if products_override is not None else MOCK_ERP_PRODUCTS

    def _handler(request: httpx.Request) -> httpx.Response:
        if fail_mode == "connect_error":
            raise httpx.ConnectError("Mock ERP unreachable", request=request)
        if fail_mode == "503":
            return httpx.Response(503, json={"detail": "Service unavailable"})

        path = request.url.path
        if path == "/erp/v1/health":
            return httpx.Response(
                200,
                json={"status": "ok", "service": "mock-erp", "database": "connected"},
            )

        if request.headers.get("X-ERP-API-Key") != "test-erp-key":
            return httpx.Response(401, json={"detail": "Invalid ERP API key"})

        if path == "/erp/v1/products":
            return httpx.Response(
                200,
                json={"items": products, "total": len(products)},
            )
        if path == "/erp/v1/suppliers":
            part_number = request.url.params.get("part_number")
            if part_number:
                scoped = SUPPLIERS_BY_PART.get(part_number, [])
                return httpx.Response(200, json={"items": scoped, "total": len(scoped)})
            return httpx.Response(
                200,
                json={"items": MOCK_ERP_SUPPLIERS, "total": len(MOCK_ERP_SUPPLIERS)},
            )
        if path == "/erp/v1/purchase-prices":
            supplier_code = request.url.params.get("supplier_code")
            items = [
                p
                for p in MOCK_ERP_PRICES
                if not supplier_code or p["supplier_code"] == supplier_code
            ]
            return httpx.Response(200, json={"items": items, "total": len(items)})
        if path.startswith("/erp/v1/inventory/"):
            pn = path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json={
                    "product_id": 1,
                    "part_number": pn,
                    "on_hand_qty": 12,
                    "reserved_qty": 2,
                    "available_qty": 10,
                    "avg_purchase_price": "195.00",
                    "updated_at": "2026-12-14T00:00:00Z",
                },
            )
        return httpx.Response(404, json={"detail": "Not found"})

    return ErpClient(
        base_url="http://mock-erp.test:8001",
        api_key="test-erp-key",
        timeout=2.0,
        transport=httpx.MockTransport(_handler),
    )


@pytest.fixture()
def erp_wired_client(db_session: Session) -> Generator[TestClient, None, None]:
    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_erp_client] = lambda: _make_mock_erp_client()
    with TestClient(app) as test_client:
        yield test_client


def test_customers_crud_patch_guard_and_manager_approval(
    client: TestClient,
    db_session: Session,
    staff_token: str,
    manager_token: str,
) -> None:
    staff_headers = {"Authorization": f"Bearer {staff_token}"}
    mgr_headers = {"Authorization": f"Bearer {manager_token}"}
    manager_user = db_session.query(User).filter(User.email == "manager@tradeflow.local").one()

    # Seeded customers visible via GET with pagination & search
    list_resp = client.get("/api/v1/customers?q=ocean", headers=staff_headers)
    assert list_resp.status_code == 200
    body = list_resp.json()
    assert body["total"] == 1
    assert body["items"][0]["company_name"] == "Ocean Marine Engineering"
    ocean_id = body["items"][0]["id"]

    # Detail includes rfq_case_count
    db_session.add(RfqCase(case_no="CASE-2026-001", customer_id=ocean_id))
    db_session.commit()
    detail_resp = client.get(f"/api/v1/customers/{ocean_id}", headers=staff_headers)
    assert detail_resp.status_code == 200
    assert detail_resp.json()["rfq_case_count"] == 1

    # STAFF requesting status=ACTIVE directly -> 403 MANAGER_APPROVAL_REQUIRED
    staff_active_create = client.post(
        "/api/v1/customers",
        headers=staff_headers,
        json={"company_name": "Unauthorized Active Buyer", "status": "ACTIVE"},
    )
    assert staff_active_create.status_code == 403
    assert staff_active_create.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # STAFF omitting status -> 201 DRAFT with approved_by=None
    staff_omitted_create = client.post(
        "/api/v1/customers",
        headers=staff_headers,
        json={
            "company_name": "Nordic Shipyards AS",
            "country": "Norway",
            "contact_name": "Erik Solberg",
            "contact_email": "procurement@nordicshipyards.example",
        },
    )
    assert staff_omitted_create.status_code == 201
    draft_customer = staff_omitted_create.json()
    assert draft_customer["status"] == "DRAFT"
    assert draft_customer["approved_by"] is None
    assert draft_customer["is_new_customer"] is True
    draft_id = draft_customer["id"]

    # MANAGER omitting status -> 201 ACTIVE with approved_by == manager.id
    mgr_create = client.post(
        "/api/v1/customers",
        headers=mgr_headers,
        json={"company_name": "Aegean Maritime Ltd", "country": "Greece"},
    )
    assert mgr_create.status_code == 201
    assert mgr_create.json()["status"] == "ACTIVE"
    assert mgr_create.json()["approved_by"] == manager_user.id
    mgr_customer_id = mgr_create.json()["id"]

    # Duplicate name -> 409
    dup_resp = client.post(
        "/api/v1/customers",
        headers=staff_headers,
        json={"company_name": "nordic shipyards as"},
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json()["code"] == "DUPLICATE_CUSTOMER"

    # PATCH bypasses on DRAFT (DRAFT->ACTIVE and two-step DRAFT->INACTIVE) rejected with 403
    for headers in (staff_headers, mgr_headers):
        for target_status in ("ACTIVE", "INACTIVE"):
            bypass_resp = client.patch(
                f"/api/v1/customers/{draft_id}",
                headers=headers,
                json={"status": target_status},
            )
            assert bypass_resp.status_code == 403
            assert bypass_resp.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # Unapproved INACTIVE customer cannot be activated via PATCH even by MANAGER
    unapproved_inactive = Customer(
        company_name="Legacy Unapproved Corp",
        status="INACTIVE",
        approved_by=None,
    )
    db_session.add(unapproved_inactive)
    db_session.commit()
    unapproved_activate = client.patch(
        f"/api/v1/customers/{unapproved_inactive.id}",
        headers=mgr_headers,
        json={"status": "ACTIVE"},
    )
    assert unapproved_activate.status_code == 403
    assert unapproved_activate.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # STAFF cannot change status of an already-approved customer; MANAGER can
    staff_deactivate = client.patch(
        f"/api/v1/customers/{mgr_customer_id}",
        headers=staff_headers,
        json={"status": "INACTIVE"},
    )
    assert staff_deactivate.status_code == 403
    assert staff_deactivate.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    mgr_deactivate = client.patch(
        f"/api/v1/customers/{mgr_customer_id}",
        headers=mgr_headers,
        json={"status": "INACTIVE"},
    )
    assert mgr_deactivate.status_code == 200
    assert mgr_deactivate.json()["status"] == "INACTIVE"

    mgr_reactivate = client.patch(
        f"/api/v1/customers/{mgr_customer_id}",
        headers=mgr_headers,
        json={"status": "ACTIVE"},
    )
    assert mgr_reactivate.status_code == 200
    assert mgr_reactivate.json()["status"] == "ACTIVE"

    # Regular PATCH of profile fields on DRAFT still works
    edit_resp = client.patch(
        f"/api/v1/customers/{draft_id}",
        headers=staff_headers,
        json={"country": "Norway (Oslo)"},
    )
    assert edit_resp.status_code == 200
    assert edit_resp.json()["country"] == "Norway (Oslo)"
    assert edit_resp.json()["status"] == "DRAFT"

    # STAFF calling /approve -> 403 MANAGER_APPROVAL_REQUIRED
    staff_approve = client.post(
        f"/api/v1/customers/{draft_id}/approve",
        headers=staff_headers,
        json={"default_payment_terms": "30% Advance, 70% Prior to Shipment"},
    )
    assert staff_approve.status_code == 403
    assert staff_approve.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # MANAGER calling /approve -> 200 ACTIVE with approved_by & approved_at
    mgr_approve = client.post(
        f"/api/v1/customers/{draft_id}/approve",
        headers=mgr_headers,
        json={
            "default_payment_terms": "30% Advance, 70% Prior to Shipment",
            "notes": "Approved under new customer credit policy",
        },
    )
    assert mgr_approve.status_code == 200
    approved = mgr_approve.json()
    assert approved["id"] == draft_id
    assert approved["customer_id"] == draft_id
    assert approved["status"] == "ACTIVE"
    assert approved["default_payment_terms"] == "30% Advance, 70% Prior to Shipment"
    assert approved["approved_role"] == "MANAGER"
    assert approved["approved_by"] == manager_user.id
    assert approved["approved_at"] is not None

    # Re-approving an already ACTIVE customer -> 409 INVALID_STATE_TRANSITION
    reapprove = client.post(f"/api/v1/customers/{draft_id}/approve", headers=mgr_headers)
    assert reapprove.status_code == 409
    assert reapprove.json()["code"] == "INVALID_STATE_TRANSITION"


def test_products_fuzzy_search_trade_meta_sot_and_erp_sync(
    erp_wired_client: TestClient,
    db_session: Session,
    staff_token: str,
) -> None:
    headers = {"Authorization": f"Bearer {staff_token}"}

    # Fuzzy search HP200A matches HP-200A-KIT and HP-200
    search_resp = erp_wired_client.get("/api/v1/products?q=HP200A", headers=headers)
    assert search_resp.status_code == 200
    part_numbers = {item["part_number"] for item in search_resp.json()["items"]}
    assert {"HP-200", "HP-200A-KIT"}.issubset(part_numbers)

    # Exact filter by part_number
    exact_resp = erp_wired_client.get("/api/v1/products?part_number=HP-200", headers=headers)
    assert exact_resp.status_code == 200
    assert exact_resp.json()["total"] == 1
    hp200 = exact_resp.json()["items"][0]
    assert hp200["hs_code"] == "8413.60"
    assert hp200["origin_country"] == "Japan"
    hp200_id = hp200["id"]

    # PATCH trade-meta rejects ERP-owned field `unit` with 422
    bad_patch = erp_wired_client.patch(
        f"/api/v1/products/{hp200_id}/trade-meta",
        headers=headers,
        json={"hs_code": "8413.60", "unit": "BOX"},
    )
    assert bad_patch.status_code == 422
    assert bad_patch.json()["code"] == "REQUEST_SCHEMA_ERROR"

    # PATCH trade-meta updates hs_code, origin_country, and notes
    ok_patch = erp_wired_client.patch(
        f"/api/v1/products/{hp200_id}/trade-meta",
        headers=headers,
        json={
            "hs_code": "8413.60.9000",
            "origin_country": "Japan (Osaka)",
            "notes": "Verified by customs broker",
        },
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["hs_code"] == "8413.60.9000"
    assert ok_patch.json()["origin_country"] == "Japan (Osaka)"
    assert ok_patch.json()["notes"] == "Verified by customs broker"

    # Trigger ERP master sync -> updates HP-200, creates FP-450, populates suppliers_json
    sync_resp = erp_wired_client.post("/api/v1/erp/sync/master", headers=headers)
    assert sync_resp.status_code == 200
    sync_body = sync_resp.json()
    assert sync_body["products_synced"] == 4
    assert sync_body["products_created"] == 1
    assert sync_body["products_updated"] == 3
    assert sync_body["suppliers_checked"] == 2
    assert len(sync_body["sync_log_ids"]) == 2

    # Verify products_cache.suppliers_json populated: HP-200 -> 2 suppliers, MP-900 -> 0 suppliers
    hp200_row = db_session.query(ProductCache).filter(ProductCache.part_number == "HP-200").one()
    mp900_row = db_session.query(ProductCache).filter(ProductCache.part_number == "MP-900").one()
    assert len(hp200_row.suppliers_json) == 2
    assert {s["erp_supplier_code"] for s in hp200_row.suppliers_json} == {"SUP-001", "SUP-002"}
    assert mp900_row.suppliers_json == []

    # Confirm trade-meta was NOT overwritten while ERP product_name WAS updated
    after_resp = erp_wired_client.get(f"/api/v1/products/{hp200_id}", headers=headers)
    assert after_resp.status_code == 200
    after_data = after_resp.json()
    assert after_data["product_name"] == "Hydraulic Pump HP-200 (ERP Updated)"
    assert after_data["hs_code"] == "8413.60.9000"
    assert after_data["origin_country"] == "Japan (Osaka)"
    assert after_data["trade_meta_notes"] == "Verified by customs broker"
    assert after_data["erp_available"] is True
    assert after_data["realtime_inventory"]["available_qty"] == 10
    assert len(after_data["registered_suppliers"]) == 2

    # Inventory proxy logs INVENTORY_CHECK in erp_sync_logs
    inv_resp = erp_wired_client.get(f"/api/v1/products/{hp200_id}/inventory", headers=headers)
    assert inv_resp.status_code == 200
    assert inv_resp.json()["available_qty"] == 10

    # Product suppliers proxy returns suppliers & purchase prices
    sup_resp = erp_wired_client.get(f"/api/v1/products/{hp200_id}/suppliers", headers=headers)
    assert sup_resp.status_code == 200
    assert len(sup_resp.json()["suppliers"]) == 2
    assert len(sup_resp.json()["purchase_prices"]) == 1

    # Sync logs endpoint shows PRODUCTS_SYNC, SUPPLIERS_SYNC, INVENTORY_CHECK
    logs_resp = erp_wired_client.get("/api/v1/erp/sync-logs", headers=headers)
    assert logs_resp.status_code == 200
    log_types = {row["sync_type"] for row in logs_resp.json()["items"]}
    assert {"PRODUCTS_SYNC", "SUPPLIERS_SYNC", "INVENTORY_CHECK"}.issubset(log_types)

    # ERP health, suppliers, purchase-prices endpoints (including erp_supplier_code alias)
    health_resp = erp_wired_client.get("/api/v1/erp/health", headers=headers)
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "connected"

    erp_sup_resp = erp_wired_client.get("/api/v1/erp/suppliers", headers=headers)
    assert erp_sup_resp.status_code == 200
    assert erp_sup_resp.json()["total"] == 2

    erp_price_resp = erp_wired_client.get(
        "/api/v1/erp/purchase-prices?erp_supplier_code=SUP-001",
        headers=headers,
    )
    assert erp_price_resp.status_code == 200
    assert erp_price_resp.json()["total"] == 1

    # Verify new ERP product FP-450 was cached without inventing trade meta
    fp450 = db_session.query(ProductCache).filter(ProductCache.part_number == "FP-450").one()
    assert fp450.unit == "SET"
    assert (
        db_session.query(ProductTradeMeta)
        .filter(ProductTradeMeta.product_cache_id == fp450.id)
        .one_or_none()
        is None
    )


def test_erp_unreachable_offline_supplier_fallback_and_failed_sync_log(
    db_session: Session,
    staff_token: str,
) -> None:
    # First sync while ERP is reachable so suppliers_json is cached on HP-200
    online_client = _make_mock_erp_client()
    online_client.sync_master_data(db_session)

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_erp_client] = lambda: _make_mock_erp_client(
        fail_mode="connect_error"
    )
    headers = {"Authorization": f"Bearer {staff_token}"}

    with TestClient(app) as tc:
        health_resp = tc.get("/api/v1/erp/health", headers=headers)
        assert health_resp.status_code == 200
        assert health_resp.json()["status"] == "degraded"

        # Product detail degrades gracefully AND falls back to cached suppliers_json
        hp200 = db_session.query(ProductCache).filter(ProductCache.part_number == "HP-200").one()
        detail_resp = tc.get(f"/api/v1/products/{hp200.id}", headers=headers)
        assert detail_resp.status_code == 200
        detail_body = detail_resp.json()
        assert detail_body["erp_available"] is False
        assert detail_body["realtime_inventory"] is None
        assert len(detail_body["registered_suppliers"]) == 2
        assert {s["supplier_code"] for s in detail_body["registered_suppliers"]} == {
            "SUP-001",
            "SUP-002",
        }

        # Master sync returns 503 ERP_UNAVAILABLE and records FAILED sync log
        sync_resp = tc.post("/api/v1/erp/sync/master", headers=headers)
        assert sync_resp.status_code == 503
        assert sync_resp.json()["code"] == "ERP_UNAVAILABLE"

        failed_logs = (
            db_session.query(ErpSyncLog)
            .filter(ErpSyncLog.sync_type == "PRODUCTS_SYNC", ErpSyncLog.status == "FAILED")
            .all()
        )
        assert len(failed_logs) == 1
        assert failed_logs[0].error_message


def test_erp_sync_handles_id_swap_collision_and_malformed_payload(
    db_session: Session,
    staff_token: str,
) -> None:
    # 1) Swapped erp_product_id values between HP-200 and BV-150 should upsert without collision
    swapped_products = [
        {
            "id": 2,
            "part_number": "HP-200",
            "product_name": "Hydraulic Pump HP-200",
            "spec": "Swapped ID 2",
            "category": "Hydraulic System",
            "unit": "EA",
            "manufacturer": "Kagawa Marine Machinery",
            "is_active": True,
        },
        {
            "id": 1,
            "part_number": "BV-150",
            "product_name": "Ball Valve BV-150",
            "spec": "Swapped ID 1",
            "category": "Valves & Piping",
            "unit": "EA",
            "manufacturer": "Hanbit Valve Co.",
            "is_active": True,
        },
    ]
    swap_client = _make_mock_erp_client(products_override=swapped_products)
    result = swap_client.sync_master_data(db_session)
    assert result["products_synced"] == 2
    hp200 = db_session.query(ProductCache).filter(ProductCache.part_number == "HP-200").one()
    bv150 = db_session.query(ProductCache).filter(ProductCache.part_number == "BV-150").one()
    assert hp200.erp_product_id == 2
    assert bv150.erp_product_id == 1

    # 2) Malformed ERP product payload rolls back, writes FAILED PRODUCTS_SYNC log, raises 502
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_erp_client] = lambda: _make_mock_erp_client(
        products_override=[{"id": "not-an-int", "part_number": "BAD-1"}]
    )
    headers = {"Authorization": f"Bearer {staff_token}"}
    with TestClient(app) as tc:
        bad_sync = tc.post("/api/v1/erp/sync/master", headers=headers)
        assert bad_sync.status_code == 502
        assert bad_sync.json()["code"] == "ERP_REQUEST_FAILED"

    failed_logs = (
        db_session.query(ErpSyncLog)
        .filter(ErpSyncLog.sync_type == "PRODUCTS_SYNC", ErpSyncLog.status == "FAILED")
        .all()
    )
    assert len(failed_logs) == 1


def test_settings_get_and_manager_only_patch_with_validation(
    client: TestClient,
    staff_token: str,
    manager_token: str,
) -> None:
    staff_headers = {"Authorization": f"Bearer {staff_token}"}
    mgr_headers = {"Authorization": f"Bearer {manager_token}"}

    # Any Auth can GET all 13 canonical settings
    get_resp = client.get("/api/v1/settings", headers=staff_headers)
    assert get_resp.status_code == 200
    data = get_resp.json()
    assert len(data) == 13
    assert data["default_markup_rate"] == "25.00"
    assert data["min_gross_margin_rate"] == "15.00"
    assert data["ocr_confidence_threshold"] == "70.00"
    assert data["rag_similarity_threshold"] == "0.70"
    assert data["rag_top_k"] == 5
    assert data["agent_max_steps"] == 12
    assert data["llm_pii_masking_enabled"] is True

    # STAFF -> 403 on PATCH
    staff_patch = client.patch(
        "/api/v1/settings",
        headers=staff_headers,
        json={"default_markup_rate": "30.00"},
    )
    assert staff_patch.status_code == 403
    assert staff_patch.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # MANAGER -> 422 on out-of-range, bool-for-int, non-bool-for-bool, or unknown keys
    for invalid_payload in (
        {"default_markup_rate": "-1.00"},
        {"min_gross_margin_rate": "105.00"},
        {"ocr_confidence_threshold": "120.00"},
        {"rag_similarity_threshold": "1.50"},
        {"rag_top_k": 25},
        {"rag_top_k": True},
        {"agent_max_steps": 99},
        {"agent_max_steps": False},
        {"quotation_validity_days": True},
        {"llm_pii_masking_enabled": "yes"},
        {"llm_pii_masking_enabled": 1},
        {"unknown_key": 123},
    ):
        bad_resp = client.patch("/api/v1/settings", headers=mgr_headers, json=invalid_payload)
        assert bad_resp.status_code == 422

    # MANAGER -> 200 partial update persists cleanly
    ok_patch = client.patch(
        "/api/v1/settings",
        headers=mgr_headers,
        json={
            "default_markup_rate": "28.5",
            "min_gross_margin_rate": 18,
            "rag_top_k": 8,
            "agent_max_steps": 15,
            "llm_pii_masking_enabled": False,
        },
    )
    assert ok_patch.status_code == 200
    updated = ok_patch.json()
    assert updated["default_markup_rate"] == "28.50"
    assert updated["min_gross_margin_rate"] == "18.00"
    assert updated["rag_top_k"] == 8
    assert updated["agent_max_steps"] == 15
    assert updated["quotation_validity_days"] == 30
    assert updated["llm_pii_masking_enabled"] is False

    # Verify persistence via GET
    verify_resp = client.get("/api/v1/settings", headers=staff_headers)
    assert verify_resp.status_code == 200
    assert verify_resp.json()["default_markup_rate"] == "28.50"
    assert verify_resp.json()["min_gross_margin_rate"] == "18.00"
    assert verify_resp.json()["rag_top_k"] == 8
    assert verify_resp.json()["agent_max_steps"] == 15
    assert verify_resp.json()["llm_pii_masking_enabled"] is False
