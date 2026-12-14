"""Unit & integration tests for Mock ERP STEP 3 Read APIs (/erp/v1/*)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.db import get_db, init_db
from app.main import app
from app.models import ErpProduct, ErpPurchasePriceHistory, ErpSupplier
from app.seed import seed_mock_erp

TEST_API_KEY = "test-erp-read-api-key-98765"
AUTH_HEADERS = {"X-ERP-API-Key": TEST_API_KEY}


@pytest.fixture()
def seeded_db(tmp_path: Path):
    db_file = tmp_path / "mock_erp_read_test.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    init_db(target_engine=engine)
    TestingSessionLocal = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        class_=Session,
    )
    session = TestingSessionLocal()
    seed_mock_erp(session)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(seeded_db: Session, monkeypatch: pytest.MonkeyPatch):
    def _override_get_db():
        yield seeded_db

    def _override_get_settings() -> Settings:
        return Settings(
            MOCK_ERP_DB_URL="sqlite:///:memory:",
            ERP_API_KEY=TEST_API_KEY,
            ERP_SIMULATION_ENABLED=True,
        )

    monkeypatch.setattr("app.main.init_db", lambda: None)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = _override_get_settings
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "path",
    [
        "/erp/v1/products",
        "/erp/v1/products/HP-200",
        "/erp/v1/inventory",
        "/erp/v1/inventory/HP-200",
        "/erp/v1/suppliers",
        "/erp/v1/purchase-prices",
    ],
)
def test_read_endpoints_reject_missing_or_invalid_api_key(
    client: TestClient,
    path: str,
) -> None:
    missing_resp = client.get(path)
    assert missing_resp.status_code == 401
    assert missing_resp.json()["code"] == "INVALID_ERP_API_KEY"

    invalid_resp = client.get(path, headers={"X-ERP-API-Key": "wrong-secret"})
    assert invalid_resp.status_code == 401
    assert invalid_resp.json()["code"] == "INVALID_ERP_API_KEY"


def test_list_and_get_products(client: TestClient, seeded_db: Session) -> None:
    resp = client.get("/erp/v1/products", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 5
    part_numbers = [item["part_number"] for item in body["items"]]
    assert part_numbers == ["HP-200", "BV-150", "HP-200A-KIT", "SG-300", "MP-900"]

    first = body["items"][0]
    assert set(first.keys()) == {
        "id",
        "part_number",
        "product_name",
        "spec",
        "category",
        "unit",
        "manufacturer",
        "is_active",
        "updated_at",
    }
    assert first["spec"] is not None
    assert first["unit"] == "EA"

    # Case-insensitive search across part_number / product_name / manufacturer
    q_resp = client.get("/erp/v1/products", params={"q": "kagawa"}, headers=AUTH_HEADERS)
    assert q_resp.status_code == 200
    assert q_resp.json()["total"] == 2
    assert {item["part_number"] for item in q_resp.json()["items"]} == {
        "HP-200",
        "HP-200A-KIT",
    }

    # Exact part_number filter
    exact_resp = client.get("/erp/v1/products", params={"part_number": "BV-150"}, headers=AUTH_HEADERS)
    assert exact_resp.status_code == 200
    assert exact_resp.json()["total"] == 1
    assert exact_resp.json()["items"][0]["part_number"] == "BV-150"

    # updated_since filter (future cutoff returns 0)
    future_iso = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    delta_resp = client.get(
        "/erp/v1/products",
        params={"updated_since": future_iso},
        headers=AUTH_HEADERS,
    )
    assert delta_resp.status_code == 200
    assert delta_resp.json()["total"] == 0

    # Single product lookup
    single_resp = client.get("/erp/v1/products/HP-200", headers=AUTH_HEADERS)
    assert single_resp.status_code == 200
    single = single_resp.json()
    assert single["part_number"] == "HP-200"
    assert single["product_name"] == "Hydraulic Pump HP-200"
    assert single["manufacturer"] == "Kagawa Marine Machinery"

    # Unknown product -> 404 PRODUCT_NOT_FOUND
    not_found = client.get("/erp/v1/products/NO-SUCH-PART", headers=AUTH_HEADERS)
    assert not_found.status_code == 404
    assert not_found.json()["code"] == "PRODUCT_NOT_FOUND"

    # Inactive filtering
    inactive = ErpProduct(
        part_number="OLD-001",
        product_name="Deprecated Valve",
        unit="EA",
        is_active=False,
    )
    seeded_db.add(inactive)
    seeded_db.commit()

    active_only = client.get("/erp/v1/products", headers=AUTH_HEADERS)
    assert active_only.json()["total"] == 5

    with_inactive = client.get(
        "/erp/v1/products",
        params={"include_inactive": "true"},
        headers=AUTH_HEADERS,
    )
    assert with_inactive.json()["total"] == 6


def test_inventory_batch_and_single(client: TestClient) -> None:
    # Batch query for HP-200 and BV-150
    batch_resp = client.get(
        "/erp/v1/inventory",
        params={"part_numbers": "HP-200,BV-150"},
        headers=AUTH_HEADERS,
    )
    assert batch_resp.status_code == 200
    items = batch_resp.json()["items"]
    assert len(items) == 2
    by_part = {item["part_number"]: item for item in items}
    assert set(by_part.keys()) == {"HP-200", "BV-150"}
    for pn in ("HP-200", "BV-150"):
        assert by_part[pn]["on_hand_qty"] == 0
        assert by_part[pn]["reserved_qty"] == 0
        assert by_part[pn]["available_qty"] == 0
        assert by_part[pn]["avg_purchase_price"] is None
        assert "product_id" in by_part[pn]
        assert "updated_at" in by_part[pn]

    # Unfiltered inventory returns all 5 active products
    all_resp = client.get("/erp/v1/inventory", headers=AUTH_HEADERS)
    assert all_resp.status_code == 200
    assert len(all_resp.json()["items"]) == 5

    # Single inventory lookup for HP-200A-KIT
    kit_resp = client.get("/erp/v1/inventory/HP-200A-KIT", headers=AUTH_HEADERS)
    assert kit_resp.status_code == 200
    kit = kit_resp.json()
    assert kit["part_number"] == "HP-200A-KIT"
    assert kit["on_hand_qty"] == 50
    assert kit["reserved_qty"] == 0
    assert kit["available_qty"] == 50
    assert kit["avg_purchase_price"] == "80.00"

    # Unknown part -> 404 PRODUCT_NOT_FOUND
    missing = client.get("/erp/v1/inventory/UNKNOWN-999", headers=AUTH_HEADERS)
    assert missing.status_code == 404
    assert missing.json()["code"] == "PRODUCT_NOT_FOUND"


def test_suppliers_all_and_filtered_by_part_number(client: TestClient) -> None:
    # All suppliers without part_number
    all_resp = client.get("/erp/v1/suppliers", headers=AUTH_HEADERS)
    assert all_resp.status_code == 200
    all_body = all_resp.json()
    assert all_body["total"] == 2
    for sup in all_body["items"]:
        assert sup["lead_time_days"] is None
        assert sup["last_quoted_price"] is None
        assert sup["is_preferred"] is None
        assert sup["product_count"] == 3

    # Search filter q
    q_resp = client.get("/erp/v1/suppliers", params={"q": "sample"}, headers=AUTH_HEADERS)
    assert q_resp.status_code == 200
    assert q_resp.json()["total"] == 1
    assert q_resp.json()["items"][0]["supplier_code"] == "SUP-002"

    # Filtered by part_number=HP-200 (ordered by is_preferred DESC, lead_time_days ASC)
    hp_resp = client.get(
        "/erp/v1/suppliers",
        params={"part_number": "HP-200"},
        headers=AUTH_HEADERS,
    )
    assert hp_resp.status_code == 200
    hp_body = hp_resp.json()
    assert hp_body["total"] == 2
    assert [s["supplier_code"] for s in hp_body["items"]] == ["SUP-001", "SUP-002"]
    assert hp_body["items"][0]["last_quoted_price"] == "200.00"
    assert hp_body["items"][0]["lead_time_days"] == 21
    assert hp_body["items"][0]["is_preferred"] is True
    assert hp_body["items"][1]["last_quoted_price"] == "205.00"
    assert hp_body["items"][1]["lead_time_days"] == 35
    assert hp_body["items"][1]["is_preferred"] is False

    # MP-900 has zero registered suppliers
    mp_resp = client.get(
        "/erp/v1/suppliers",
        params={"part_number": "MP-900"},
        headers=AUTH_HEADERS,
    )
    assert mp_resp.status_code == 200
    assert mp_resp.json() == {"items": [], "total": 0}


def test_purchase_prices_filters_and_ordering(
    client: TestClient,
    seeded_db: Session,
) -> None:
    # Add a newer price entry for HP-200 / SUP-001 to verify DESC ordering
    hp200 = seeded_db.scalar(select(ErpProduct).where(ErpProduct.part_number == "HP-200"))
    sup1 = seeded_db.scalar(select(ErpSupplier).where(ErpSupplier.supplier_code == "SUP-001"))
    assert hp200 is not None and sup1 is not None
    seeded_db.add(
        ErpPurchasePriceHistory(
            product_id=hp200.id,
            supplier_id=sup1.id,
            unit_price=Decimal("198.50"),
            currency="USD",
            source_po_id=None,
            effective_date=date(2026, 12, 1),
        )
    )
    seeded_db.commit()

    resp = client.get(
        "/erp/v1/purchase-prices",
        params={"part_number": "HP-200", "supplier_code": "SUP-001"},
        headers=AUTH_HEADERS,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert [item["unit_price"] for item in body["items"]] == ["198.50", "200.00"]
    assert [item["effective_date"] for item in body["items"]] == ["2026-12-01", "2026-11-01"]
    first = body["items"][0]
    assert set(first.keys()) == {
        "id",
        "product_id",
        "part_number",
        "supplier_id",
        "supplier_code",
        "supplier_name",
        "unit_price",
        "currency",
        "effective_date",
        "source_po_id",
        "created_at",
    }
    assert first["currency"] == "USD"
    assert first["supplier_name"] == "Demo Parts Supplier"

    # Also verify erp_supplier_code alias works identically
    alias_resp = client.get(
        "/erp/v1/purchase-prices",
        params={"part_number": "HP-200", "erp_supplier_code": "SUP-001"},
        headers=AUTH_HEADERS,
    )
    assert alias_resp.status_code == 200
    assert alias_resp.json()["total"] == 2
    assert alias_resp.json()["items"][0]["supplier_code"] == "SUP-001"


def test_format_money_uses_round_half_up() -> None:
    from app.schemas import format_money

    assert format_money(None) is None
    assert format_money(Decimal("1.005")) == "1.01"
    assert format_money(Decimal("2.005")) == "2.01"
    assert format_money(Decimal(200)) == "200.00"

