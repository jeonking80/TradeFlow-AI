"""Real PostgreSQL integration tests for STEP 3 & Alembic zero-drift verification.

Runs against the live PostgreSQL `tradeflow` database (`TRADEFLOW_DB_URL`), verifying:
- `alembic upgrade head` & `alembic check` exit code 0 (zero ORM/DB drift)
- Customer CRUD + DRAFT approval & two-step bypass guards + STAFF/MANAGER create RBAC
- `POST /api/v1/erp/sync/master` populates `products_cache` + `suppliers_json` & `erp_sync_logs`
- Offline fallback returns cached `suppliers_json` when Mock ERP is unreachable
- `PATCH /api/v1/products/{id}/trade-meta` persists across ERP re-sync & rejects `unit` (422)
- PostgreSQL `pg_trgm` fuzzy search (`GET /api/v1/products?q=HP200A`) returns HP-200A-KIT & HP-200
- `GET` & `PATCH /api/v1/settings` RBAC & persistence on real PostgreSQL JSONB
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.core.security import create_access_token
from app.db import get_db
from app.main import create_app
from app.models.enums import UserRole
from app.models.master import ProductCache, User
from app.seed import seed_database
from app.services.erp_client import ErpClient, get_erp_client

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PG_URL = "postgresql+psycopg://tradeflow:tradeflow_dev_pw@localhost:5432/tradeflow"


def _resolve_pg_url() -> str:
    raw = os.environ.get("TRADEFLOW_DB_URL") or get_settings().tradeflow_db_url or DEFAULT_PG_URL
    if raw.startswith("postgresql://"):
        return raw.replace("postgresql://", "postgresql+psycopg://", 1)
    return raw


def _check_postgres_reachable(db_url: str) -> bool:
    if not db_url.startswith("postgresql"):
        return False
    engine = create_engine(db_url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except OperationalError:
        return False
    finally:
        engine.dispose()


PG_URL = _resolve_pg_url()
PG_AVAILABLE = _check_postgres_reachable(PG_URL)

pytestmark = pytest.mark.skipif(
    not PG_AVAILABLE,
    reason=f"PostgreSQL database not reachable at configured TRADEFLOW_DB_URL ({PG_URL})",
)


def _alembic_bin() -> str:
    candidate = Path(sys.executable).parent / "alembic"
    if candidate.is_file():
        return str(candidate)
    return "alembic"


def _run_alembic(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["TRADEFLOW_DB_URL"] = PG_URL
    return subprocess.run(
        [_alembic_bin(), *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _mock_erp_client_for_pg(*, fail_connect: bool = False) -> ErpClient:
    products: list[dict[str, Any]] = [
        {
            "id": 1,
            "part_number": "HP-200",
            "product_name": "Hydraulic Pump HP-200 (Synced From ERP)",
            "spec": "High-pressure marine axial piston hydraulic pump, 200 bar rated",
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
            "spec": "SUS316 marine flanged ball valve, DN150, PN16",
            "category": "Valves & Piping",
            "unit": "EA",
            "manufacturer": "Hanbit Valve Co.",
            "is_active": True,
            "updated_at": "2026-12-14T00:00:00Z",
        },
        {
            "id": 3,
            "part_number": "HP-200A-KIT",
            "product_name": "Hydraulic Pump HP-200A Repair Kit",
            "spec": "Overhaul seal & valve plate repair kit for HP-200A series",
            "category": "Repair Kits",
            "unit": "EA",
            "manufacturer": "Kagawa Marine Machinery",
            "is_active": True,
            "updated_at": "2026-12-14T00:00:00Z",
        },
        {
            "id": 4,
            "part_number": "SG-300",
            "product_name": "Shaft Seal Gasket SG-300",
            "spec": "Marine stern tube shaft mechanical seal gasket, 300mm",
            "category": "Seals & Gaskets",
            "unit": "EA",
            "manufacturer": "Busan Marine Seal",
            "is_active": True,
            "updated_at": "2026-12-14T00:00:00Z",
        },
        {
            "id": 5,
            "part_number": "MP-900",
            "product_name": "Marine Pressure Sensor MP-900",
            "spec": "4-20mA marine engine room pressure transmitter, IP67",
            "category": "Sensors & Instruments",
            "unit": "EA",
            "manufacturer": "Rhine Marine Instruments",
            "is_active": True,
            "updated_at": "2026-12-14T00:00:00Z",
        },
    ]
    suppliers: list[dict[str, Any]] = [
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
    suppliers_by_part: dict[str, list[dict[str, Any]]] = {
        "HP-200": suppliers,
        "BV-150": suppliers,
        "HP-200A-KIT": [suppliers[1]],
        "SG-300": [suppliers[0]],
        "MP-900": [],
    }

    def _handler(request: httpx.Request) -> httpx.Response:
        if fail_connect:
            raise httpx.ConnectError("Mock ERP offline", request=request)
        path = request.url.path
        if path == "/erp/v1/health":
            return httpx.Response(
                200,
                json={"status": "ok", "service": "mock-erp", "database": "connected"},
            )
        if path == "/erp/v1/products":
            return httpx.Response(200, json={"items": products, "total": len(products)})
        if path == "/erp/v1/suppliers":
            part_number = request.url.params.get("part_number")
            if part_number:
                scoped = suppliers_by_part.get(part_number, [])
                return httpx.Response(200, json={"items": scoped, "total": len(scoped)})
            return httpx.Response(200, json={"items": suppliers, "total": len(suppliers)})
        if path.startswith("/erp/v1/inventory/"):
            pn = path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json={
                    "product_id": 1,
                    "part_number": pn,
                    "on_hand_qty": 0,
                    "reserved_qty": 0,
                    "available_qty": 0,
                    "avg_purchase_price": None,
                    "updated_at": "2026-12-14T00:00:00Z",
                },
            )
        if path == "/erp/v1/purchase-prices":
            return httpx.Response(200, json={"items": [], "total": 0})
        return httpx.Response(404, json={"detail": "Not found"})

    return ErpClient(
        base_url="http://mock-erp.pgtest:8001",
        api_key="pgtest-key",
        timeout=2.0,
        transport=httpx.MockTransport(_handler),
    )


def _truncate_and_reseed(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as db:
        db.execute(
            text(
                "TRUNCATE TABLE "
                "erp_sync_logs, rfq_case_items, rfq_cases, "
                "product_trade_meta, products_cache, customers, "
                "system_settings, users "
                "RESTART IDENTITY CASCADE"
            )
        )
        db.commit()
        seed_database(db)


@pytest.fixture(scope="module")
def pg_engine():
    upgrade = _run_alembic("upgrade", "head")
    assert upgrade.returncode == 0, (
        f"alembic upgrade head failed:\n{upgrade.stdout}\n{upgrade.stderr}"
    )

    engine = create_engine(PG_URL, pool_pre_ping=True, future=True)
    yield engine
    engine.dispose()


@pytest.fixture()
def pg_client(
    pg_engine,
) -> Generator[tuple[TestClient, str, str, sessionmaker[Session]], None, None]:
    SessionFactory = sessionmaker(
        bind=pg_engine,
        class_=Session,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    _truncate_and_reseed(SessionFactory)

    with SessionFactory() as db:
        staff = db.query(User).filter(User.email == "staff@tradeflow.local").one()
        manager = db.query(User).filter(User.email == "manager@tradeflow.local").one()
        staff_token, _ = create_access_token(
            user_id=staff.id,
            email=staff.email,
            role=UserRole.STAFF,
        )
        manager_token, _ = create_access_token(
            user_id=manager.id,
            email=manager.email,
            role=UserRole.MANAGER,
        )

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_erp_client] = _mock_erp_client_for_pg

    try:
        with TestClient(app) as tc:
            yield tc, staff_token, manager_token, SessionFactory
    finally:
        # Leave PostgreSQL in clean seeded demo state after every test
        _truncate_and_reseed(SessionFactory)


def test_alembic_check_zero_drift(pg_engine) -> None:
    """Alembic check against real PostgreSQL must report zero schema/constraint drift."""
    result = _run_alembic("check")
    assert result.returncode == 0, (
        f"alembic check detected drift!\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "No new upgrade operations detected." in result.stdout


def test_postgres_customer_crud_and_draft_approval_rbac(
    pg_client: tuple[TestClient, str, str, sessionmaker[Session]],
) -> None:
    tc, staff_token, manager_token, session_factory = pg_client
    staff_h = {"Authorization": f"Bearer {staff_token}"}
    mgr_h = {"Authorization": f"Bearer {manager_token}"}

    with session_factory() as db:
        manager = db.query(User).filter(User.email == "manager@tradeflow.local").one()
        manager_id = manager.id

    # STAFF requesting ACTIVE directly -> 403
    staff_active = tc.post(
        "/api/v1/customers",
        headers=staff_h,
        json={"company_name": "Direct Active Attempt", "status": "ACTIVE"},
    )
    assert staff_active.status_code == 403
    assert staff_active.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # STAFF creating with omitted status -> 201 DRAFT with approved_by=None
    create_resp = tc.post(
        "/api/v1/customers",
        headers=staff_h,
        json={
            "company_name": "Baltic Marine Group",
            "country": "Finland",
            "contact_name": "Mikko Lind",
            "contact_email": "rfq@balticmarine.example",
        },
    )
    assert create_resp.status_code == 201
    assert create_resp.json()["status"] == "DRAFT"
    assert create_resp.json()["approved_by"] is None
    cid = create_resp.json()["id"]

    # MANAGER creating with omitted status -> 201 ACTIVE with approved_by=manager_id
    mgr_create = tc.post(
        "/api/v1/customers",
        headers=mgr_h,
        json={"company_name": "Nordic Offshore AS", "country": "Norway"},
    )
    assert mgr_create.status_code == 201
    assert mgr_create.json()["status"] == "ACTIVE"
    assert mgr_create.json()["approved_by"] == manager_id

    # Fuzzy search via pg_trgm on PostgreSQL
    search_resp = tc.get("/api/v1/customers?q=Baltc Marin", headers=staff_h)
    assert search_resp.status_code == 200
    assert any(c["id"] == cid for c in search_resp.json()["items"])

    # Two-step bypass DRAFT -> INACTIVE and direct DRAFT -> ACTIVE blocked with 403
    for target in ("INACTIVE", "ACTIVE"):
        patch_bypass = tc.patch(
            f"/api/v1/customers/{cid}",
            headers=staff_h,
            json={"status": target},
        )
        assert patch_bypass.status_code == 403
        assert patch_bypass.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # STAFF -> 403 on /approve
    staff_approve = tc.post(f"/api/v1/customers/{cid}/approve", headers=staff_h)
    assert staff_approve.status_code == 403
    assert staff_approve.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # MANAGER -> 200 ACTIVE with approved_by
    mgr_approve = tc.post(
        f"/api/v1/customers/{cid}/approve",
        headers=mgr_h,
        json={"default_payment_terms": "30% Advance, 70% Prior to Shipment"},
    )
    assert mgr_approve.status_code == 200
    approved = mgr_approve.json()
    assert approved["status"] == "ACTIVE"
    assert approved["approved_by"] == manager_id
    assert approved["approved_role"] == "MANAGER"


def test_postgres_erp_sync_trade_meta_sot_and_pg_trgm_fuzzy_search(
    pg_client: tuple[TestClient, str, str, sessionmaker[Session]],
) -> None:
    tc, staff_token, _, session_factory = pg_client
    headers = {"Authorization": f"Bearer {staff_token}"}

    # 1) Real PostgreSQL pg_trgm fuzzy search: "HP200A" matches both HP-200A-KIT and HP-200
    fuzzy_resp = tc.get("/api/v1/products?q=HP200A", headers=headers)
    assert fuzzy_resp.status_code == 200
    found_parts = [item["part_number"] for item in fuzzy_resp.json()["items"]]
    assert "HP-200A-KIT" in found_parts
    assert "HP-200" in found_parts
    assert "MP-900" not in found_parts

    hp200 = next(item for item in fuzzy_resp.json()["items"] if item["part_number"] == "HP-200")
    hp200_id = hp200["id"]

    # 2) Patching ERP-owned field `unit` must fail with 422
    reject_unit = tc.patch(
        f"/api/v1/products/{hp200_id}/trade-meta",
        headers=headers,
        json={"hs_code": "8413.60", "unit": "PCS"},
    )
    assert reject_unit.status_code == 422

    # 3) Update TradeFlow-owned trade-meta (hs_code, origin_country, notes)
    update_meta = tc.patch(
        f"/api/v1/products/{hp200_id}/trade-meta",
        headers=headers,
        json={
            "hs_code": "8413.60.10",
            "origin_country": "Japan (Kobe)",
            "notes": "Customs verified HS code",
        },
    )
    assert update_meta.status_code == 200

    # 4) Sync master data from Mock ERP -> updates products_cache + suppliers_json, logs sync
    sync_resp = tc.post("/api/v1/erp/sync/master", headers=headers)
    assert sync_resp.status_code == 200
    sync_data = sync_resp.json()
    assert sync_data["products_synced"] == 5
    assert sync_data["suppliers_checked"] == 2
    assert len(sync_data["sync_log_ids"]) == 2

    # Verify PostgreSQL JSONB suppliers_json: HP-200 has 2 suppliers, MP-900 has 0
    with session_factory() as db:
        hp200_row = db.query(ProductCache).filter(ProductCache.part_number == "HP-200").one()
        mp900_row = db.query(ProductCache).filter(ProductCache.part_number == "MP-900").one()
        assert len(hp200_row.suppliers_json) == 2
        assert {s["erp_supplier_code"] for s in hp200_row.suppliers_json} == {"SUP-001", "SUP-002"}
        assert mp900_row.suppliers_json == []

    # 5) Verify trade-meta survived ERP re-sync intact while ERP product_name updated
    detail_resp = tc.get(f"/api/v1/products/{hp200_id}", headers=headers)
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["product_name"] == "Hydraulic Pump HP-200 (Synced From ERP)"
    assert detail["hs_code"] == "8413.60.10"
    assert detail["origin_country"] == "Japan (Kobe)"
    assert detail["trade_meta_notes"] == "Customs verified HS code"

    # 6) Switch Mock ERP offline -> detail falls back to 2 cached suppliers in JSONB
    tc.app.dependency_overrides[get_erp_client] = lambda: _mock_erp_client_for_pg(fail_connect=True)
    offline_detail = tc.get(f"/api/v1/products/{hp200_id}", headers=headers)
    assert offline_detail.status_code == 200
    offline_body = offline_detail.json()
    assert offline_body["erp_available"] is False
    assert offline_body["realtime_inventory"] is None
    assert len(offline_body["registered_suppliers"]) == 2
    assert {s["supplier_code"] for s in offline_body["registered_suppliers"]} == {
        "SUP-001",
        "SUP-002",
    }

    # 7) Verify erp_sync_logs recorded both PRODUCTS_SYNC and SUPPLIERS_SYNC
    logs_resp = tc.get("/api/v1/erp/sync-logs", headers=headers)
    assert logs_resp.status_code == 200
    sync_types = {item["sync_type"] for item in logs_resp.json()["items"]}
    assert {"PRODUCTS_SYNC", "SUPPLIERS_SYNC"}.issubset(sync_types)


def test_postgres_settings_rbac_and_jsonb_persistence(
    pg_client: tuple[TestClient, str, str, sessionmaker[Session]],
) -> None:
    tc, staff_token, manager_token, _ = pg_client
    staff_h = {"Authorization": f"Bearer {staff_token}"}
    mgr_h = {"Authorization": f"Bearer {manager_token}"}

    # Any Auth GET
    get_resp = tc.get("/api/v1/settings", headers=staff_h)
    assert get_resp.status_code == 200
    assert get_resp.json()["default_markup_rate"] == "25.00"

    # STAFF PATCH -> 403
    staff_patch = tc.patch(
        "/api/v1/settings",
        headers=staff_h,
        json={"default_markup_rate": "30.00"},
    )
    assert staff_patch.status_code == 403
    assert staff_patch.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # MANAGER PATCH -> 200
    mgr_patch = tc.patch(
        "/api/v1/settings",
        headers=mgr_h,
        json={
            "default_markup_rate": "27.25",
            "min_gross_margin_rate": "16.50",
            "rag_similarity_threshold": "0.72",
            "agent_max_steps": 14,
        },
    )
    assert mgr_patch.status_code == 200
    body = mgr_patch.json()
    assert body["default_markup_rate"] == "27.25"
    assert body["min_gross_margin_rate"] == "16.50"
    assert body["rag_similarity_threshold"] == "0.72"
    assert body["agent_max_steps"] == 14

    # Re-read from PostgreSQL confirms persistence
    verify = tc.get("/api/v1/settings", headers=staff_h)
    assert verify.status_code == 200
    assert verify.json()["default_markup_rate"] == "27.25"
    assert verify.json()["rag_similarity_threshold"] == "0.72"
    assert verify.json()["agent_max_steps"] == 14
