"""Unit & integration tests for Mock ERP STEP 8 Write, Idempotency & Fault-Injection APIs."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.db import get_db, init_db
from app.fault_injector import fault_injector
from app.main import app
from app.models import (
    ErpProduct,
    ErpProductSupplier,
    ErpPurchaseOrder,
    ErpPurchasePriceHistory,
    ErpSupplier,
)
from app.seed import seed_mock_erp

TEST_API_KEY = "test-erp-write-api-key-54321"
AUTH_HEADERS = {"X-ERP-API-Key": TEST_API_KEY}


@pytest.fixture()
def seeded_db(tmp_path: Path):
    db_file = tmp_path / "mock_erp_write_test.db"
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
    fault_injector.reset()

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
        fault_injector.reset()
        app.dependency_overrides.clear()


def _sample_po_payload(total_amount: str = "3040.00") -> dict[str, object]:
    return {
        "external_po_no": "PO-2026-001",
        "erp_supplier_code": "SUP-001",
        "currency": "USD",
        "total_amount": total_amount,
        "expected_delivery_date": "2027-01-01",
        "items": [
            {"part_number": "HP-200", "quantity": 10, "unit_cost": "200.00"},
            {"part_number": "BV-150", "quantity": 20, "unit_cost": "52.00"},
        ],
    }


def test_po_register_rejects_missing_or_invalid_uuid(client: TestClient) -> None:
    # Missing Idempotency-Key -> 400 INVALID_UUID
    res_missing = client.post(
        "/erp/v1/purchase-orders",
        headers=AUTH_HEADERS,
        json=_sample_po_payload(),
    )
    assert res_missing.status_code == 400
    assert res_missing.json()["code"] == "INVALID_UUID"

    # Malformed string -> 400 INVALID_UUID
    res_bad = client.post(
        "/erp/v1/purchase-orders",
        headers={**AUTH_HEADERS, "Idempotency-Key": "not-a-valid-uuid"},
        json=_sample_po_payload(),
    )
    assert res_bad.status_code == 400
    assert res_bad.json()["code"] == "INVALID_UUID"

    # Non-canonical (missing hyphens) -> 400 INVALID_UUID
    non_canonical = uuid.uuid4().hex
    res_hex = client.post(
        "/erp/v1/purchase-orders",
        headers={**AUTH_HEADERS, "Idempotency-Key": non_canonical},
        json=_sample_po_payload(),
    )
    assert res_hex.status_code == 400
    assert res_hex.json()["code"] == "INVALID_UUID"


def test_po_register_idempotent_replay_and_conflict(
    client: TestClient,
    seeded_db: Session,
) -> None:
    idem_key = str(uuid.uuid4())
    headers = {**AUTH_HEADERS, "Idempotency-Key": idem_key}

    # 1. First registration -> 201 Created, idempotent_replay=False
    first = client.post(
        "/erp/v1/purchase-orders",
        headers=headers,
        json=_sample_po_payload(),
    )
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["erp_po_no"].startswith("ERP-PO-")
    assert first_body["external_po_no"] == "PO-2026-001"
    assert first_body["idempotency_key"] == idem_key
    assert first_body["status"] == "REGISTERED"
    assert first_body["idempotent_replay"] is False

    # Verify DB has exactly 1 PO row and updated price history
    po_count = seeded_db.execute(select(func.count(ErpPurchaseOrder.id))).scalar_one()
    assert po_count == 1

    # 2. Replay with identical key & canonical payload (different item order) -> 200 OK
    reordered_payload = _sample_po_payload()
    reordered_payload["items"] = [
        {"part_number": "BV-150", "quantity": 20, "unit_cost": "52.0"},
        {"part_number": "HP-200", "quantity": 10, "unit_cost": "200"},
    ]
    replay = client.post(
        "/erp/v1/purchase-orders",
        headers=headers,
        json=reordered_payload,
    )
    assert replay.status_code == 200, replay.text
    replay_body = replay.json()
    assert replay_body["erp_po_no"] == first_body["erp_po_no"]
    assert replay_body["idempotent_replay"] is True

    # Still exactly 1 DB row
    assert seeded_db.execute(select(func.count(ErpPurchaseOrder.id))).scalar_one() == 1

    # 2b. Calling POST /erp/v1/purchase-prices with the same source_erp_po_no is idempotent (200 OK)
    po_row = seeded_db.scalar(
        select(ErpPurchaseOrder).where(ErpPurchaseOrder.erp_po_no == first_body["erp_po_no"])
    )
    assert po_row is not None
    for part_no, unit_cost in (("HP-200", "200.00"), ("BV-150", "52.00")):
        dedup_price = client.post(
            "/erp/v1/purchase-prices",
            headers=AUTH_HEADERS,
            json={
                "part_number": part_no,
                "erp_supplier_code": "SUP-001",
                "unit_price": unit_cost,
                "currency": "USD",
                "source_erp_po_no": first_body["erp_po_no"],
            },
        )
        assert dedup_price.status_code == 200, dedup_price.text
        assert dedup_price.json()["source_po_id"] == po_row.id

    po_price_rows = seeded_db.execute(
        select(func.count(ErpPurchasePriceHistory.id)).where(
            ErpPurchasePriceHistory.source_po_id == po_row.id
        )
    ).scalar_one()
    assert po_price_rows == 2  # Exactly 1 row per PO line item, zero duplicates

    # 3. Same key with DIFFERENT payload -> 409 IDEMPOTENCY_KEY_CONFLICT
    conflict = client.post(
        "/erp/v1/purchase-orders",
        headers=headers,
        json=_sample_po_payload(total_amount="9999.00"),
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # 3b. Same external_po_no with a DIFFERENT Idempotency-Key -> 409 DUPLICATE_EXTERNAL_PO_NO
    different_key_headers = {**AUTH_HEADERS, "Idempotency-Key": str(uuid.uuid4())}
    dup_ext = client.post(
        "/erp/v1/purchase-orders",
        headers=different_key_headers,
        json=_sample_po_payload(),
    )
    assert dup_ext.status_code == 409
    assert dup_ext.json()["code"] == "DUPLICATE_EXTERNAL_PO_NO"
    assert seeded_db.execute(select(func.count(ErpPurchaseOrder.id))).scalar_one() == 1

    # 3c. Replaying original Idempotency-Key STILL returns 200 idempotent_replay=True
    replay_again = client.post(
        "/erp/v1/purchase-orders",
        headers=headers,
        json=_sample_po_payload(),
    )
    assert replay_again.status_code == 200
    assert replay_again.json()["idempotent_replay"] is True
    assert replay_again.json()["erp_po_no"] == first_body["erp_po_no"]

    # 4. GET list & single detail endpoints
    list_res = client.get(
        "/erp/v1/purchase-orders",
        params={"external_po_no": "PO-2026-001", "erp_supplier_code": "SUP-001"},
        headers=AUTH_HEADERS,
    )
    assert list_res.status_code == 200
    assert list_res.json()["total"] == 1
    assert list_res.json()["items"][0]["erp_po_no"] == first_body["erp_po_no"]

    detail_res = client.get(
        f"/erp/v1/purchase-orders/{first_body['erp_po_no']}",
        headers=AUTH_HEADERS,
    )
    assert detail_res.status_code == 200
    assert detail_res.json()["total_amount"] == "3040.00"
    assert len(detail_res.json()["items"]) == 2


def test_po_register_validates_supplier_product_and_extra_fields(client: TestClient) -> None:
    headers = {**AUTH_HEADERS, "Idempotency-Key": str(uuid.uuid4())}

    bad_supplier = _sample_po_payload()
    bad_supplier["erp_supplier_code"] = "SUP-999"
    res_sup = client.post("/erp/v1/purchase-orders", headers=headers, json=bad_supplier)
    assert res_sup.status_code == 404
    assert res_sup.json()["code"] == "SUPPLIER_NOT_FOUND"

    bad_product = _sample_po_payload()
    bad_product["items"] = [{"part_number": "NO-SUCH-PART", "quantity": 5, "unit_cost": "10.00"}]
    res_prod = client.post("/erp/v1/purchase-orders", headers=headers, json=bad_product)
    assert res_prod.status_code == 404
    assert res_prod.json()["code"] == "PRODUCT_NOT_FOUND"

    extra_field = _sample_po_payload()
    extra_field["unexpected_field"] = "forbidden"
    res_extra = client.post("/erp/v1/purchase-orders", headers=headers, json=extra_field)
    assert res_extra.status_code == 422


def test_record_purchase_price_and_upsert_supplier_mapping(
    client: TestClient,
    seeded_db: Session,
) -> None:
    # MP-900 has no supplier mapping initially
    res = client.post(
        "/erp/v1/purchase-prices",
        headers=AUTH_HEADERS,
        json={
            "part_number": "MP-900",
            "erp_supplier_code": "SUP-001",
            "unit_price": "145.50",
            "currency": "USD",
            "effective_date": "2026-12-14",
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["part_number"] == "MP-900"
    assert body["supplier_code"] == "SUP-001"
    assert body["unit_price"] == "145.50"

    mp900 = seeded_db.scalar(select(ErpProduct).where(ErpProduct.part_number == "MP-900"))
    sup1 = seeded_db.scalar(select(ErpSupplier).where(ErpSupplier.supplier_code == "SUP-001"))
    assert mp900 is not None and sup1 is not None

    mapping = seeded_db.scalar(
        select(ErpProductSupplier).where(
            ErpProductSupplier.product_id == mp900.id,
            ErpProductSupplier.supplier_id == sup1.id,
        )
    )
    assert mapping is not None
    assert str(mapping.last_unit_price) == "145.50"

    history_count = seeded_db.execute(
        select(func.count(ErpPurchasePriceHistory.id)).where(
            ErpPurchasePriceHistory.product_id == mp900.id
        )
    ).scalar_one()
    assert history_count == 1


def test_inventory_reserve_release_and_over_reserve_409(client: TestClient) -> None:
    # SG-300 starts at on_hand=100, reserved=0, available=100
    res1 = client.post(
        "/erp/v1/inventory/reserve",
        headers=AUTH_HEADERS,
        json={"items": [{"part_number": "SG-300", "quantity": 30}]},
    )
    assert res1.status_code == 200, res1.text
    sg = res1.json()["items"][0]
    assert sg["part_number"] == "SG-300"
    assert sg["on_hand_qty"] == 100
    assert sg["reserved_qty"] == 30
    assert sg["available_qty"] == 70

    # Over-reserve (requesting 71 when available=70) -> 409 INSUFFICIENT_INVENTORY (atomic!)
    res_over = client.post(
        "/erp/v1/inventory/reserve",
        headers=AUTH_HEADERS,
        json={
            "items": [
                {"part_number": "HP-200A-KIT", "quantity": 5},
                {"part_number": "SG-300", "quantity": 71},
            ]
        },
    )
    assert res_over.status_code == 409
    assert res_over.json()["code"] == "INSUFFICIENT_INVENTORY"

    # Verify HP-200A-KIT was NOT partially reserved due to atomic rollback
    kit_inv = client.get("/erp/v1/inventory/HP-200A-KIT", headers=AUTH_HEADERS).json()
    assert kit_inv["reserved_qty"] == 0
    assert kit_inv["available_qty"] == 50

    # Release SG-300 reserved quantity safely (even over-releasing clamps at 0)
    rel = client.post(
        "/erp/v1/inventory/release",
        headers=AUTH_HEADERS,
        json={"items": [{"part_number": "SG-300", "quantity": 999}]},
    )
    assert rel.status_code == 200
    assert rel.json()["items"][0]["reserved_qty"] == 0
    assert rel.json()["items"][0]["available_qty"] == 100


def test_fault_injection_503_leaves_zero_rows_and_retry_succeeds(
    client: TestClient,
    seeded_db: Session,
) -> None:
    # Arm 1-time 503 fault on POST /erp/v1/purchase-orders
    arm = client.post(
        "/erp/v1/admin/fault-injection",
        headers=AUTH_HEADERS,
        json={
            "target_endpoint": "POST /erp/v1/purchase-orders",
            "fail_next_n": 1,
            "status_code": 503,
            "delay_seconds": 0.0,
        },
    )
    assert arm.status_code == 200
    assert arm.json()["simulation_enabled"] is True
    assert len(arm.json()["rules"]) == 1
    assert arm.json()["rules"][0]["remaining_failures"] == 1

    # Check GET status endpoint
    status_res = client.get("/erp/v1/admin/fault-injection", headers=AUTH_HEADERS)
    assert status_res.status_code == 200
    assert status_res.json()["rules"][0]["remaining_failures"] == 1

    idem_key = str(uuid.uuid4())
    headers = {**AUTH_HEADERS, "Idempotency-Key": idem_key}

    # Attempt 1 -> 503 ERP_SIMULATED_UNAVAILABLE, 0 rows written!
    fail_res = client.post(
        "/erp/v1/purchase-orders",
        headers=headers,
        json=_sample_po_payload(),
    )
    assert fail_res.status_code == 503
    assert fail_res.json()["code"] == "ERP_SIMULATED_UNAVAILABLE"
    assert seeded_db.execute(select(func.count(ErpPurchaseOrder.id))).scalar_one() == 0

    # Attempt 2 with SAME Idempotency-Key -> 201 Created!
    ok_res = client.post(
        "/erp/v1/purchase-orders",
        headers=headers,
        json=_sample_po_payload(),
    )
    assert ok_res.status_code == 201, ok_res.text
    assert ok_res.json()["idempotent_replay"] is False
    assert seeded_db.execute(select(func.count(ErpPurchaseOrder.id))).scalar_one() == 1

    # Header-based 503 trigger
    hdr_fail = client.post(
        "/erp/v1/purchase-orders",
        headers={**headers, "X-ERP-Simulate-Failure": "503"},
        json=_sample_po_payload(),
    )
    assert hdr_fail.status_code == 503
    assert hdr_fail.json()["code"] == "ERP_SIMULATED_UNAVAILABLE"


def test_fault_injection_blocked_when_simulation_disabled(
    seeded_db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _override_get_db():
        yield seeded_db

    def _override_disabled_settings() -> Settings:
        return Settings(
            MOCK_ERP_DB_URL="sqlite:///:memory:",
            ERP_API_KEY=TEST_API_KEY,
            ERP_SIMULATION_ENABLED=False,
        )

    monkeypatch.setattr("app.main.init_db", lambda: None)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = _override_disabled_settings
    try:
        with TestClient(app) as disabled_client:
            res_post = disabled_client.post(
                "/erp/v1/admin/fault-injection",
                headers=AUTH_HEADERS,
                json={"target_endpoint": "POST /erp/v1/purchase-orders", "fail_next_n": 1},
            )
            assert res_post.status_code == 403
            assert res_post.json()["code"] == "SIMULATION_DISABLED"

            res_get = disabled_client.get(
                "/erp/v1/admin/fault-injection",
                headers=AUTH_HEADERS,
            )
            assert res_get.status_code == 403
            assert res_get.json()["code"] == "SIMULATION_DISABLED"
    finally:
        app.dependency_overrides.clear()


def test_fault_injection_inventory_reserve_and_unsupported_endpoint_422(
    client: TestClient,
) -> None:
    # 1. Unsupported target_endpoint -> 422 UNSUPPORTED_FAULT_ENDPOINT
    for bad_endpoint in ("GET /erp/v1/products", "POST /erp/v1/unknown", "DELETE /erp/v1/items"):
        bad_res = client.post(
            "/erp/v1/admin/fault-injection",
            headers=AUTH_HEADERS,
            json={"target_endpoint": bad_endpoint, "fail_next_n": 1, "status_code": 503},
        )
        assert bad_res.status_code == 422, bad_res.text
        bad_body = bad_res.json()
        assert bad_body["code"] == "UNSUPPORTED_FAULT_ENDPOINT"
        assert set(bad_body["details"]["supported_endpoints"]) == {
            "POST /ERP/V1/INVENTORY/RESERVE",
            "POST /ERP/V1/PURCHASE-ORDERS",
        }

    # 2. Arm 1-time 503 fault on POST /erp/v1/inventory/reserve (with extra whitespace & lowercase)
    arm_inv = client.post(
        "/erp/v1/admin/fault-injection",
        headers=AUTH_HEADERS,
        json={
            "target_endpoint": "  post   /erp/v1/inventory/reserve ",
            "fail_next_n": 1,
            "status_code": 503,
        },
    )
    assert arm_inv.status_code == 200, arm_inv.text
    assert arm_inv.json()["rules"][0]["target_endpoint"] == "POST /ERP/V1/INVENTORY/RESERVE"

    # First reserve attempt hits 503 and leaves SG-300 reserved_qty == 0
    fail_res = client.post(
        "/erp/v1/inventory/reserve",
        headers=AUTH_HEADERS,
        json={"items": [{"part_number": "SG-300", "quantity": 10}]},
    )
    assert fail_res.status_code == 503
    assert fail_res.json()["code"] == "ERP_SIMULATED_UNAVAILABLE"

    inv_after_fail = client.get("/erp/v1/inventory/SG-300", headers=AUTH_HEADERS).json()
    assert inv_after_fail["reserved_qty"] == 0
    assert inv_after_fail["available_qty"] == 100

    # Second reserve attempt succeeds cleanly
    ok_res = client.post(
        "/erp/v1/inventory/reserve",
        headers=AUTH_HEADERS,
        json={"items": [{"part_number": "SG-300", "quantity": 10}]},
    )
    assert ok_res.status_code == 200, ok_res.text
    assert ok_res.json()["items"][0]["reserved_qty"] == 10

    # Header-based 503 trigger on /inventory/reserve
    hdr_fail = client.post(
        "/erp/v1/inventory/reserve",
        headers={**AUTH_HEADERS, "X-ERP-Simulate-Failure": "503"},
        json={"items": [{"part_number": "SG-300", "quantity": 5}]},
    )
    assert hdr_fail.status_code == 503
    assert hdr_fail.json()["code"] == "ERP_SIMULATED_UNAVAILABLE"


def test_mock_erp_default_simulation_disabled_and_production_security_guard(
    seeded_db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import validate_production_security

    # 1. Default ERP_SIMULATION_ENABLED is False when env var is unset
    monkeypatch.delenv("ERP_SIMULATION_ENABLED", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    default_settings = Settings(_env_file=None)
    assert default_settings.ERP_SIMULATION_ENABLED is False
    assert default_settings.erp_simulation_enabled is False

    # Unset default returns 403 SIMULATION_DISABLED on /admin/fault-injection
    def _override_get_db():
        yield seeded_db

    monkeypatch.setattr("app.main.init_db", lambda: None)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        MOCK_ERP_DB_URL="sqlite:///:memory:",
        ERP_API_KEY=TEST_API_KEY,
    )
    try:
        with TestClient(app) as default_client:
            res = default_client.post(
                "/erp/v1/admin/fault-injection",
                headers=AUTH_HEADERS,
                json={"target_endpoint": "POST /erp/v1/purchase-orders", "fail_next_n": 1},
            )
            assert res.status_code == 403
            assert res.json()["code"] == "SIMULATION_DISABLED"
    finally:
        app.dependency_overrides.clear()

    # 2. Dev & test environments allow defaults
    validate_production_security(Settings(_env_file=None, APP_ENV="development"))
    validate_production_security(Settings(_env_file=None, APP_ENV="test"))

    # 3. Production environment rejects default/weak API key, dev DB password, and simulation=True
    with pytest.raises(RuntimeError) as exc_all:
        validate_production_security(
            Settings(
                _env_file=None,
                APP_ENV="production",
                ERP_API_KEY="dev-mock-erp-api-key",
                MOCK_ERP_DB_URL="postgresql+psycopg://tradeflow:tradeflow_dev_pw@db:5432/mock_erp",
                ERP_SIMULATION_ENABLED=True,
            )
        )
    msg_all = str(exc_all.value)
    assert "ERP_API_KEY" in msg_all
    assert "MOCK_ERP_DB_URL" in msg_all
    assert "ERP_SIMULATION_ENABLED" in msg_all

    # Short, whitespace-padded, or URL-encoded dev DB password also rejected
    with pytest.raises(RuntimeError, match="ERP_API_KEY"):
        validate_production_security(
            Settings(
                _env_file=None,
                APP_ENV="production",
                ERP_API_KEY="   short-key   ",
                MOCK_ERP_DB_URL="postgresql+psycopg://erp:StrongProdPass99!@db:5432/mock_erp",
                ERP_SIMULATION_ENABLED=False,
            )
        )

    with pytest.raises(RuntimeError, match="MOCK_ERP_DB_URL"):
        validate_production_security(
            Settings(
                _env_file=None,
                APP_ENV="production",
                ERP_API_KEY="prod-strong-erp-api-key-9876543210",
                MOCK_ERP_DB_URL=(
                    "postgresql+psycopg://erp:tradeflow%5Fdev%5Fpw@db:5432/mock_erp"
                ),
                ERP_SIMULATION_ENABLED=False,
            )
        )

    # 4. Valid production settings pass cleanly
    validate_production_security(
        Settings(
            _env_file=None,
            APP_ENV="production",
            ERP_API_KEY="prod-strong-erp-api-key-9876543210",
            MOCK_ERP_DB_URL="postgresql+psycopg://erp:StrongProdPass99!@db:5432/mock_erp",
            ERP_SIMULATION_ENABLED=False,
        )
    )


def test_mock_erp_seed_refuses_in_production_unless_explicitly_allowed(
    seeded_db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("ALLOW_PROD_DEMO_SEED", raising=False)
    get_settings.cache_clear()
    try:
        with pytest.raises(
            RuntimeError,
            match="Refusing to seed default demo data in production environment.",
        ):
            seed_mock_erp(seeded_db)

        monkeypatch.setenv("ALLOW_PROD_DEMO_SEED", "true")
        summary = seed_mock_erp(seeded_db)
        assert summary["products"] >= 1
    finally:
        get_settings.cache_clear()


def test_inventory_reserve_and_release_idempotency_key_and_scoped_isolation(
    client: TestClient,
) -> None:
    """H3: Inventory reserve/release with Idempotency-Key is idempotent, conflict-checked, and scoped."""
    key_a = str(uuid.uuid5(uuid.NAMESPACE_URL, "tradeflow:inventory-reserve:CASE-2026-H3-A"))
    key_b = str(uuid.uuid5(uuid.NAMESPACE_URL, "tradeflow:inventory-reserve:CASE-2026-H3-B"))
    key_unknown = str(uuid.uuid5(uuid.NAMESPACE_URL, "tradeflow:inventory-reserve:CASE-2026-UNKNOWN"))

    # 1. Invalid Idempotency-Key rejected with 422 INVALID_IDEMPOTENCY_KEY
    for endpoint in ("/erp/v1/inventory/reserve", "/erp/v1/inventory/release"):
        bad = client.post(
            endpoint,
            headers={**AUTH_HEADERS, "Idempotency-Key": "not-a-valid-uuid"},
            json={"items": [{"part_number": "SG-300", "quantity": 5}]},
        )
        assert bad.status_code == 422, bad.text
        assert bad.json()["code"] == "INVALID_IDEMPOTENCY_KEY"

    # 2. First reservation for Case A (25 EA) succeeds -> reserved_qty = 25, replayed = False
    res_a1 = client.post(
        "/erp/v1/inventory/reserve",
        headers={**AUTH_HEADERS, "Idempotency-Key": key_a},
        json={"items": [{"part_number": "SG-300", "quantity": 25}]},
    )
    assert res_a1.status_code == 200, res_a1.text
    body_a1 = res_a1.json()
    assert body_a1["replayed"] is False
    assert body_a1["items"][0]["reserved_qty"] == 25
    assert body_a1["items"][0]["available_qty"] == 75

    # 3. Duplicate retry with SAME Idempotency-Key & payload -> idempotent replay (NO double reserve!)
    res_a2 = client.post(
        "/erp/v1/inventory/reserve",
        headers={**AUTH_HEADERS, "Idempotency-Key": key_a},
        json={"items": [{"part_number": "SG-300", "quantity": 25}]},
    )
    assert res_a2.status_code == 200, res_a2.text
    body_a2 = res_a2.json()
    assert body_a2["replayed"] is True
    assert body_a2["items"][0]["reserved_qty"] == 25
    assert body_a2["items"][0]["available_qty"] == 75

    # 4. Reusing SAME Idempotency-Key with DIFFERENT quantity -> 409 IDEMPOTENCY_KEY_CONFLICT
    conflict = client.post(
        "/erp/v1/inventory/reserve",
        headers={**AUTH_HEADERS, "Idempotency-Key": key_a},
        json={"items": [{"part_number": "SG-300", "quantity": 30}]},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # 5. Case B reserves 15 EA under key_b -> total reserved_qty = 40
    res_b = client.post(
        "/erp/v1/inventory/reserve",
        headers={**AUTH_HEADERS, "Idempotency-Key": key_b},
        json={"items": [{"part_number": "SG-300", "quantity": 15}]},
    )
    assert res_b.status_code == 200, res_b.text
    assert res_b.json()["replayed"] is False
    assert res_b.json()["items"][0]["reserved_qty"] == 40
    assert res_b.json()["items"][0]["available_qty"] == 60

    # 6. Scoped release for Case A releases ONLY Case A's 25 EA (even if caller passes inflated qty!)
    rel_a1 = client.post(
        "/erp/v1/inventory/release",
        headers={**AUTH_HEADERS, "Idempotency-Key": key_a},
        json={"items": [{"part_number": "SG-300", "quantity": 99}]},
    )
    assert rel_a1.status_code == 200, rel_a1.text
    assert rel_a1.json()["replayed"] is False
    assert rel_a1.json()["items"][0]["reserved_qty"] == 15
    assert rel_a1.json()["items"][0]["available_qty"] == 85

    # 7. Duplicate release retry for Case A is a no-op (protects Case B's 15 EA!)
    rel_a2 = client.post(
        "/erp/v1/inventory/release",
        headers={**AUTH_HEADERS, "Idempotency-Key": key_a},
        json={"items": [{"part_number": "SG-300", "quantity": 25}]},
    )
    assert rel_a2.status_code == 200, rel_a2.text
    assert rel_a2.json()["replayed"] is True
    assert rel_a2.json()["items"][0]["reserved_qty"] == 15
    assert rel_a2.json()["items"][0]["available_qty"] == 85

    # 8. Release with unknown Idempotency-Key never decrements other cases' reservations
    rel_unknown = client.post(
        "/erp/v1/inventory/release",
        headers={**AUTH_HEADERS, "Idempotency-Key": key_unknown},
        json={"items": [{"part_number": "SG-300", "quantity": 15}]},
    )
    assert rel_unknown.status_code == 200, rel_unknown.text
    assert rel_unknown.json()["items"][0]["reserved_qty"] == 15
    assert rel_unknown.json()["items"][0]["available_qty"] == 85

    # 9. Re-reserving with an already-released Idempotency-Key returns 409
    re_reserve = client.post(
        "/erp/v1/inventory/reserve",
        headers={**AUTH_HEADERS, "Idempotency-Key": key_a},
        json={"items": [{"part_number": "SG-300", "quantity": 25}]},
    )
    assert re_reserve.status_code == 409, re_reserve.text
    assert re_reserve.json()["code"] == "RESERVATION_ALREADY_RELEASED"
    # Case B's 15 EA remains intact
    inv_after = client.get("/erp/v1/inventory/SG-300", headers=AUTH_HEADERS).json()
    assert inv_after["reserved_qty"] == 15
    assert inv_after["available_qty"] == 85

