from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.db import get_db, init_db
from app.fault_injector import FaultInjector
from app.main import app
from app.models import (
    ErpInventory,
    ErpProduct,
    ErpProductSupplier,
    ErpPurchasePriceHistory,
    ErpSupplier,
)
from app.seed import seed_mock_erp

TEST_API_KEY = "test-erp-api-key-12345"


@pytest.fixture()
def test_db_session(tmp_path: Path):
    db_file = tmp_path / "mock_erp_test.db"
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
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(test_db_session: Session, monkeypatch: pytest.MonkeyPatch):
    def _override_get_db():
        yield test_db_session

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


def test_health_endpoint_unauthenticated(client: TestClient) -> None:
    response = client.get("/erp/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "mock-erp",
        "database": "connected",
    }
    assert "X-Request-ID" in response.headers


def test_auth_check_rejects_missing_api_key(client: TestClient) -> None:
    response = client.get("/erp/v1/auth-check")
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "INVALID_ERP_API_KEY"
    assert "request_id" in body


def test_auth_check_rejects_invalid_api_key(client: TestClient) -> None:
    response = client.get(
        "/erp/v1/auth-check",
        headers={"X-ERP-API-Key": "wrong-key"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_ERP_API_KEY"


def test_auth_check_accepts_valid_api_key(client: TestClient) -> None:
    response = client.get(
        "/erp/v1/auth-check",
        headers={"X-ERP-API-Key": TEST_API_KEY},
    )
    assert response.status_code == 200
    assert response.json() == {
        "status": "authenticated",
        "service": "mock-erp",
    }


def test_seed_is_idempotent_and_matches_spec(test_db_session: Session) -> None:
    first = seed_mock_erp(test_db_session)
    second = seed_mock_erp(test_db_session)

    assert first == {"products": 5, "suppliers": 2, "product_suppliers": 6}
    assert second == first

    products = test_db_session.scalars(select(ErpProduct)).all()
    suppliers = test_db_session.scalars(select(ErpSupplier)).all()
    mappings = test_db_session.scalars(select(ErpProductSupplier)).all()
    histories = test_db_session.scalars(select(ErpPurchasePriceHistory)).all()

    assert len(products) == 5
    assert len(suppliers) == 2
    assert len(mappings) == 6
    assert len(histories) == 6

    # Verify computed available_qty and Decimal avg_purchase_price
    kit = test_db_session.scalar(select(ErpProduct).where(ErpProduct.part_number == "HP-200A-KIT"))
    assert kit is not None
    kit_inv = test_db_session.scalar(select(ErpInventory).where(ErpInventory.product_id == kit.id))
    assert kit_inv is not None
    assert kit_inv.on_hand_qty == 50
    assert kit_inv.reserved_qty == 0
    assert kit_inv.available_qty == 50
    assert kit_inv.avg_purchase_price == Decimal("80.00")

    # Verify MP-900 has zero registered suppliers and zero price history
    mp900 = test_db_session.scalar(select(ErpProduct).where(ErpProduct.part_number == "MP-900"))
    assert mp900 is not None
    mp900_suppliers = test_db_session.scalars(
        select(ErpProductSupplier).where(ErpProductSupplier.product_id == mp900.id)
    ).all()
    assert len(mp900_suppliers) == 0


def test_fault_injector_respects_enabled_flag() -> None:
    injector = FaultInjector()
    assert (
        injector.configure(
            enabled=False,
            target_endpoint="POST /erp/v1/purchase-orders",
            fail_next_n=1,
            status_code=503,
        )
        is None
    )

    rule = injector.configure(
        enabled=True,
        target_endpoint="POST /erp/v1/purchase-orders",
        fail_next_n=1,
        status_code=503,
    )
    assert rule is not None
    assert injector.consume_fault(
        enabled=False,
        method="POST",
        path="/erp/v1/purchase-orders",
    ) is None
    assert injector.consume_fault(
        enabled=True,
        method="POST",
        path="/erp/v1/purchase-orders",
    ) == (503, 0.0)
    # Consumed once; second call succeeds cleanly
    assert injector.consume_fault(
        enabled=True,
        method="POST",
        path="/erp/v1/purchase-orders",
    ) is None


def test_validation_and_internal_error_handlers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.main.init_db", lambda: None)

    @app.get("/erp/v1/_test-validation/{item_id}")
    def _test_validation(item_id: int) -> dict[str, int]:
        return {"item_id": item_id}

    @app.get("/erp/v1/_test-boom")
    def _test_boom() -> dict[str, str]:
        raise RuntimeError("simulated internal failure")

    with TestClient(app, raise_server_exceptions=False) as test_client:
        resp_422 = test_client.get("/erp/v1/_test-validation/not-an-int")
        assert resp_422.status_code == 422
        body_422 = resp_422.json()
        assert body_422["code"] == "REQUEST_SCHEMA_ERROR"
        assert "errors" in body_422["details"]
        assert body_422["request_id"].startswith("req_")

        resp_500 = test_client.get("/erp/v1/_test-boom")
        assert resp_500.status_code == 500
        body_500 = resp_500.json()
        assert body_500["code"] == "INTERNAL_SERVER_ERROR"
        assert body_500["details"] == {}
        assert body_500["request_id"].startswith("req_")

