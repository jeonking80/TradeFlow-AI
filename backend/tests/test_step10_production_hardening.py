"""STEP 10 Production Hardening & Startup Security Guard tests."""

from __future__ import annotations

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import (
    DEFAULT_DEV_ERP_API_KEY,
    DEFAULT_DEV_JWT_SECRET,
    Settings,
    get_settings,
    validate_production_security,
)
from app.db import get_db
from app.main import create_app
from app.seed import seed_all, seed_database

STRONG_PROD_JWT = "prod-jwt-secret-key-at-least-32-bytes-long-9a8b7c6d"
STRONG_PROD_ERP_KEY = "prod-erp-api-key-1234567890"
STRONG_PROD_DB_URL = "postgresql+psycopg://tradeflow_prod:Str0ngProdPass!2026@db:5432/tradeflow"
STRONG_PROD_CORS = "https://tradeflow.example.com"


def _valid_prod_settings(**overrides: object) -> Settings:
    params: dict[str, object] = {
        "APP_ENV": "production",
        "JWT_SECRET_KEY": STRONG_PROD_JWT,
        "ERP_API_KEY": STRONG_PROD_ERP_KEY,
        "TRADEFLOW_DB_URL": STRONG_PROD_DB_URL,
        "ERP_SIMULATION_ENABLED": False,
        "CORS_ORIGINS": STRONG_PROD_CORS,
    }
    params.update(overrides)
    return Settings(_env_file=None, **params)  # type: ignore[arg-type]


def test_default_erp_simulation_enabled_is_false_and_blocks_proxy_with_403(
    db_session: Session,
    staff_token: str,
    manager_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When ERP_SIMULATION_ENABLED is unset, default is False and proxy returns 403."""
    monkeypatch.delenv("ERP_SIMULATION_ENABLED", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    get_settings.cache_clear()

    default_cfg = Settings(_env_file=None)
    assert default_cfg.erp_simulation_enabled is False
    assert default_cfg.app_env == "development"

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    try:
        with TestClient(app) as tc:
            get_res = tc.get(
                "/api/v1/erp/simulate-failure",
                headers={"Authorization": f"Bearer {staff_token}"},
            )
            assert get_res.status_code == 403
            assert get_res.json()["code"] == "SIMULATION_DISABLED"

            post_res = tc.post(
                "/api/v1/erp/simulate-failure",
                headers={"Authorization": f"Bearer {manager_token}"},
                json={"target_endpoint": "POST /erp/v1/purchase-orders", "fail_next_n": 1},
            )
            assert post_res.status_code == 403
            assert post_res.json()["code"] == "SIMULATION_DISABLED"
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_validate_production_security_allows_dev_and_test_defaults() -> None:
    """Development and test environments permit default local secrets and flags."""
    dev_cfg = Settings(_env_file=None, APP_ENV="development", ERP_SIMULATION_ENABLED=True)
    test_cfg = Settings(_env_file=None, APP_ENV="  TEST ", ERP_SIMULATION_ENABLED=True)
    assert test_cfg.app_env == "test"

    validate_production_security(dev_cfg)
    validate_production_security(test_cfg)


def test_validate_production_security_passes_with_strong_production_config() -> None:
    """Strong production secrets, explicit CORS, and simulation disabled pass cleanly."""
    cfg = _valid_prod_settings()
    validate_production_security(cfg)


@pytest.mark.parametrize(
    ("overrides", "expected_marker"),
    [
        ({"JWT_SECRET_KEY": DEFAULT_DEV_JWT_SECRET}, "JWT_SECRET_KEY"),
        ({"JWT_SECRET_KEY": "Change-Me-Super-Long-JWT-Secret-Key-123456"}, "JWT_SECRET_KEY"),
        ({"JWT_SECRET_KEY": "too-short-secret-20b"}, "JWT_SECRET_KEY"),
        ({"JWT_SECRET_KEY": "   " + "a" * 20 + "   " * 5}, "JWT_SECRET_KEY"),
        ({"ERP_API_KEY": DEFAULT_DEV_ERP_API_KEY}, "ERP_API_KEY"),
        ({"ERP_API_KEY": "change-me-prod-erp-api-key"}, "ERP_API_KEY"),
        ({"ERP_API_KEY": "short-key-123"}, "ERP_API_KEY"),
        ({"ERP_API_KEY": "   short-key   "}, "ERP_API_KEY"),
        (
            {
                "TRADEFLOW_DB_URL": (
                    "postgresql+psycopg://tradeflow:tradeflow_dev_pw@db:5432/tradeflow"
                )
            },
            "TRADEFLOW_DB_URL",
        ),
        (
            {
                "TRADEFLOW_DB_URL": (
                    "postgresql+psycopg://tradeflow:tradeflow%5Fdev%5Fpw@db:5432/tradeflow"
                )
            },
            "TRADEFLOW_DB_URL",
        ),
        (
            {
                "TRADEFLOW_DB_URL": (
                    "postgresql+psycopg://tradeflow:change-me-pw@db:5432/tradeflow"
                )
            },
            "TRADEFLOW_DB_URL",
        ),
        (
            {
                "TRADEFLOW_DB_URL": (
                    "postgresql+psycopg://tradeflow:change%2Dme%2Dpw@db:5432/tradeflow"
                )
            },
            "TRADEFLOW_DB_URL",
        ),
        ({"ERP_SIMULATION_ENABLED": True}, "ERP_SIMULATION_ENABLED"),
        ({"CORS_ORIGINS": "*"}, "CORS_ORIGINS"),
        ({"CORS_ORIGINS": "https://a.example.com, *"}, "CORS_ORIGINS"),
        ({"CORS_ORIGINS": "   "}, "CORS_ORIGINS"),
    ],
)
def test_validate_production_security_rejects_each_violation(
    overrides: dict[str, object],
    expected_marker: str,
) -> None:
    """Every insecure setting individually triggers RuntimeError in production."""
    cfg = _valid_prod_settings(**overrides)
    with pytest.raises(RuntimeError, match=expected_marker):
        validate_production_security(cfg)


def test_validate_production_security_reports_all_violations_together() -> None:
    """When multiple rules fail, RuntimeError lists all 5 violation categories at once."""
    bad_cfg = Settings(
        _env_file=None,
        APP_ENV="production",
        JWT_SECRET_KEY=DEFAULT_DEV_JWT_SECRET,
        ERP_API_KEY=DEFAULT_DEV_ERP_API_KEY,
        TRADEFLOW_DB_URL="postgresql+psycopg://tradeflow:tradeflow_dev_pw@db:5432/tradeflow",
        ERP_SIMULATION_ENABLED=True,
        CORS_ORIGINS="*",
    )
    with pytest.raises(RuntimeError) as exc_info:
        validate_production_security(bad_cfg)

    msg = str(exc_info.value)
    for key in (
        "JWT_SECRET_KEY",
        "ERP_API_KEY",
        "TRADEFLOW_DB_URL",
        "ERP_SIMULATION_ENABLED",
        "CORS_ORIGINS",
    ):
        assert key in msg


def test_app_lifespan_fails_fast_in_production_with_insecure_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FastAPI startup lifespan fails immediately when APP_ENV=production uses defaults."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", DEFAULT_DEV_JWT_SECRET)
    monkeypatch.setenv("ERP_API_KEY", DEFAULT_DEV_ERP_API_KEY)
    get_settings.cache_clear()

    app = create_app()
    try:
        with pytest.raises(RuntimeError, match="Production security configuration check failed"):
            with TestClient(app):
                pass
    finally:
        get_settings.cache_clear()


def test_seed_refuses_in_production_unless_explicitly_allowed(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """seed_database() / seed_all() refuses to seed weak demo accounts in APP_ENV=production."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("ALLOW_PROD_DEMO_SEED", raising=False)
    get_settings.cache_clear()

    try:
        with pytest.raises(
            RuntimeError,
            match="Refusing to seed default demo accounts in production environment.",
        ):
            seed_all(db_session)

        with pytest.raises(
            RuntimeError,
            match="Refusing to seed default demo accounts in production environment.",
        ):
            seed_database(db_session)

        # Explicit opt-in flag ALLOW_PROD_DEMO_SEED=true allows seeding
        monkeypatch.setenv("ALLOW_PROD_DEMO_SEED", "true")
        result = seed_all(db_session)
        assert isinstance(result, dict)
        assert "users_created" in result
    finally:
        get_settings.cache_clear()
