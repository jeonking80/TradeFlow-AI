"""Isolated PostgreSQL test database utilities with hard safety guards.

Ensures integration tests NEVER mutate or truncate the development `tradeflow`
database:
- Resolves `TEST_TRADEFLOW_DB_URL` (defaulting to a sibling `*_test` database).
- Enforces `assert_safe_test_db_url(url)` before any database creation,
  migration, or destructive `TRUNCATE`.
- Bootstraps `tradeflow_test` + extensions (`vector`, `pg_trgm`, `pgcrypto`)
  + `alembic upgrade head`.
- Honors `REQUIRE_PG_TESTS=1` by failing (`pytest.fail`) instead of skipping
  when PostgreSQL is unreachable.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import URL, make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.seed import seed_database

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_TEST_PG_URL = "postgresql+psycopg://tradeflow:tradeflow_dev_pw@localhost:5432/tradeflow_test"
_SAFE_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")

_TRUNCATE_TABLES_SQL = (
    "TRUNCATE TABLE "
    "rag_query_audit_logs, knowledge_chunks, knowledge_documents, "
    "commercial_invoices, purchase_order_items, purchase_orders, "
    "quotation_items, quotations, email_drafts, pending_clarifications, "
    "agent_tool_calls, agent_runs, "
    "supplier_quote_items, supplier_quotes, supplier_rfqs, "
    "documents, rfq_case_items, rfq_cases, "
    "automation_jobs, erp_sync_logs, product_trade_meta, products_cache, "
    "customers, system_settings, users "
    "RESTART IDENTITY CASCADE"
)

_RESET_SEQUENCES = (
    "seq_case_no",
    "seq_srfq_no",
    "seq_quo_no",
    "seq_po_no",
    "seq_inv_no",
)


def _normalize_pg_driver(url: str) -> str:
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def _render_url(parsed: URL) -> str:
    return parsed.render_as_string(hide_password=False)


def _sanitize_url_for_log(url: str) -> str:
    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:
        return "<invalid-db-url>"


def resolve_test_pg_url() -> str:
    """Resolve the isolated PostgreSQL test database URL.

    Priority:
    1. `TEST_TRADEFLOW_DB_URL` environment variable.
    2. Sibling `*_test` DB derived from `TRADEFLOW_DB_URL` (env or settings).
    3. `DEFAULT_TEST_PG_URL`.
    """
    explicit = os.environ.get("TEST_TRADEFLOW_DB_URL", "").strip()
    if explicit:
        return _normalize_pg_driver(explicit)

    base_raw = (
        os.environ.get("TRADEFLOW_DB_URL", "").strip()
        or get_settings().tradeflow_db_url
        or DEFAULT_TEST_PG_URL
    )
    base_raw = _normalize_pg_driver(base_raw)
    try:
        parsed = make_url(base_raw)
    except Exception:
        return DEFAULT_TEST_PG_URL

    if not parsed.drivername.startswith("postgresql"):
        return DEFAULT_TEST_PG_URL

    db_name = parsed.database or "tradeflow"
    test_db_name = db_name if db_name.endswith("_test") else f"{db_name}_test"
    return _normalize_pg_driver(_render_url(parsed.set(database=test_db_name)))


def assert_safe_test_db_url(url: str) -> str:
    """Hard safety guard: raise RuntimeError if target DB name does not end with `_test`."""
    normalized = _normalize_pg_driver(url.strip())
    try:
        parsed = make_url(normalized)
    except Exception as exc:
        raise RuntimeError(f"Invalid PostgreSQL test database URL: {exc}") from exc

    if not parsed.drivername.startswith("postgresql"):
        raise RuntimeError(
            f"Unsafe test DB driver '{parsed.drivername}': expected a PostgreSQL URL."
        )

    db_name = parsed.database or ""
    if not db_name.endswith("_test"):
        raise RuntimeError(
            f"Refusing destructive test operation against database '{db_name}': "
            "test database name MUST end with '_test'."
        )
    if not _SAFE_DB_NAME_RE.match(db_name):
        raise RuntimeError(
            f"Unsafe test database identifier '{db_name}': "
            "only ASCII alphanumerics and '_' allowed."
        )
    return normalized


def _maintenance_url_for(test_db_url: str) -> str:
    parsed = make_url(_normalize_pg_driver(test_db_url))
    return _normalize_pg_driver(_render_url(parsed.set(database="postgres")))


def check_postgres_reachable(db_url: str) -> bool:
    """Return True if PostgreSQL server for `db_url` accepts connections."""
    normalized = _normalize_pg_driver(db_url)
    if not normalized.startswith("postgresql"):
        return False
    maint_url = _maintenance_url_for(normalized)
    engine = create_engine(maint_url, pool_pre_ping=True, future=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except OperationalError:
        return False
    finally:
        engine.dispose()


def ensure_postgres_or_skip_or_fail(test_db_url: str) -> None:
    """Validate safe test DB URL and enforce `REQUIRE_PG_TESTS=1` reachability policy."""
    safe_url = assert_safe_test_db_url(test_db_url)
    if check_postgres_reachable(safe_url):
        return

    safe_display = _sanitize_url_for_log(safe_url)
    if os.getenv("REQUIRE_PG_TESTS") == "1":
        pytest.fail(
            f"REQUIRE_PG_TESTS=1 is set, but PostgreSQL is unreachable at {safe_display}."
        )
    pytest.skip(f"PostgreSQL server not reachable at {safe_display}.")


def _alembic_bin() -> str:
    candidate = Path(sys.executable).parent / "alembic"
    if candidate.is_file():
        return str(candidate)
    return "alembic"


def run_alembic_against(test_db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run an Alembic CLI command exclusively against a verified `*_test` database."""
    safe_url = assert_safe_test_db_url(test_db_url)
    env = os.environ.copy()
    env["TRADEFLOW_DB_URL"] = safe_url
    return subprocess.run(
        [_alembic_bin(), *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def ensure_test_database_ready(test_db_url: str) -> None:
    """Create `*_test` DB if missing, install extensions, and run `alembic upgrade head`."""
    safe_url = assert_safe_test_db_url(test_db_url)
    parsed = make_url(safe_url)
    db_name = parsed.database
    assert db_name is not None

    maint_engine = create_engine(
        _maintenance_url_for(safe_url),
        isolation_level="AUTOCOMMIT",
        pool_pre_ping=True,
        future=True,
    )
    try:
        with maint_engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :db_name"),
                {"db_name": db_name},
            ).scalar_one_or_none()
            if exists is None:
                conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    finally:
        maint_engine.dispose()

    target_engine = create_engine(safe_url, pool_pre_ping=True, future=True)
    try:
        with target_engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
    finally:
        target_engine.dispose()

    upgrade = run_alembic_against(safe_url, "upgrade", "head")
    assert upgrade.returncode == 0, (
        f"alembic upgrade head failed on test DB:\n{upgrade.stdout}\n{upgrade.stderr}"
    )


def truncate_and_reseed(session_factory: sessionmaker[Session], *, db_url: str) -> None:
    """Safely truncate tables and reseed demo master data on a verified `*_test` DB."""
    assert_safe_test_db_url(db_url)
    with session_factory() as db:
        active_db = str(db.execute(text("SELECT current_database()")).scalar_one())
        if not active_db.endswith("_test"):
            raise RuntimeError(
                f"Active PostgreSQL session points to non-test database '{active_db}'; "
                "aborting TRUNCATE."
            )
        db.execute(text(_TRUNCATE_TABLES_SQL))
        for seq_name in _RESET_SEQUENCES:
            db.execute(text(f"ALTER SEQUENCE IF EXISTS {seq_name} RESTART WITH 1"))
        db.commit()
        seed_database(db)
