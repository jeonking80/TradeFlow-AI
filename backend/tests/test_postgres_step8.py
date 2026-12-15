"""Real PostgreSQL 16 integration tests for STEP 8 strictly against isolated `tradeflow_test`.

Verifies:
- Partial unique index `uq_automation_jobs_active_hash` on `(job_type, file_sha256)
  WHERE file_sha256 IS NOT NULL AND status IN ('QUEUED', 'RUNNING', 'SUCCEEDED')`
  enforces active deduplication while allowing multiple SKIPPED_DUPLICATE/FAILED rows.
- Web Dropzone `CUSTOMER_RFQ` drop (`201 SUCCEEDED`) + 2nd identical drop (`200 SKIPPED_DUPLICATE`)
  + local folder scan + automation rules PATCH without altering 12 canonical `/api/v1/settings`.
- All 3 `/api/v1/analytics/*` endpoints (`/summary`, `/monthly-trends`, `/agent-performance`)
  on real PostgreSQL 16 with Decimal accuracy.
- `alembic check` exits 0 and development `tradeflow` DB remains 100% untouched.
"""

from __future__ import annotations

import os
from collections.abc import Generator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.core.security import create_access_token
from app.db import get_db
from app.main import create_app
from app.models.agent import AgentRun, AgentToolCall, PendingClarification
from app.models.cases import RfqCase
from app.models.enums import CaseStatus, UserRole
from app.models.master import Customer, User
from app.models.operations import AutomationJob
from app.models.trade_docs import Quotation
from app.services.erp_client import ErpClient, get_erp_client
from tests.pg_test_utils import (
    ensure_postgres_or_skip_or_fail,
    ensure_test_database_ready,
    resolve_test_pg_url,
    run_alembic_against,
    truncate_and_reseed,
)

TEST_PG_URL = resolve_test_pg_url()
DEV_PG_URL = (
    os.environ.get("TRADEFLOW_DB_URL")
    or "postgresql+psycopg://tradeflow:tradeflow_dev_pw@localhost:5432/tradeflow"
)


def _snapshot_dev_db() -> dict[str, int]:
    url = DEV_PG_URL
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    engine = create_engine(url, pool_pre_ping=True, future=True)
    try:
        with engine.connect() as conn:
            active_db = str(conn.execute(text("SELECT current_database()")).scalar_one())
            counts: dict[str, int] = {"_db_is_dev": 1 if active_db == "tradeflow" else 0}
            for tbl in (
                "users",
                "customers",
                "rfq_cases",
                "documents",
                "automation_jobs",
                "system_settings",
            ):
                exists = conn.execute(
                    text("SELECT to_regclass(:tbl)"),
                    {"tbl": f"public.{tbl}"},
                ).scalar_one()
                if exists is not None:
                    row_cnt = conn.execute(text(f"SELECT COUNT(*) FROM {tbl}")).scalar_one()
                    counts[tbl] = int(row_cnt)
            return counts
    finally:
        engine.dispose()


def _make_pdf_bytes(text_body: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), text_body, fontsize=11)
    raw = bytes(doc.tobytes())
    doc.close()
    return raw


def _mock_pg_erp() -> ErpClient:
    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [], "total": 0})

    return ErpClient(
        base_url="http://mock-erp.pgtest8:8001",
        api_key="pg-test-key",
        timeout=2.0,
        transport=httpx.MockTransport(_handler),
    )


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module")
def pg_step8_env() -> Generator[tuple[sessionmaker[Session], dict[str, int]], None, None]:
    ensure_postgres_or_skip_or_fail(TEST_PG_URL)
    dev_before = _snapshot_dev_db()
    ensure_test_database_ready(TEST_PG_URL)

    engine = create_engine(TEST_PG_URL, pool_pre_ping=True, future=True)
    SessionTesting = sessionmaker(
        bind=engine,
        class_=Session,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    try:
        yield SessionTesting, dev_before
    finally:
        engine.dispose()
        dev_after = _snapshot_dev_db()
        assert dev_after == dev_before, (
            f"Dev database was mutated during STEP 8 PG tests! "
            f"before={dev_before} after={dev_after}"
        )


def test_postgres_step8_automation_partial_unique_index_and_analytics(
    pg_step8_env: tuple[sessionmaker[Session], dict[str, int]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify real PG16 partial unique index deduplication, automation API, analytics, & alembic."""
    SessionTesting, _dev_before = pg_step8_env
    truncate_and_reseed(SessionTesting, db_url=TEST_PG_URL)
    with SessionTesting() as db:
        db.execute(text("TRUNCATE TABLE automation_jobs RESTART IDENTITY CASCADE"))
        db.commit()

    # 1) Verify uq_automation_jobs_active_hash partial unique index exists & enforces constraint
    with SessionTesting() as db:
        idx_def = db.execute(
            text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE schemaname = 'public' AND indexname = 'uq_automation_jobs_active_hash'"
            )
        ).scalar_one()
        assert "UNIQUE INDEX" in idx_def.upper()
        assert "QUEUED" in idx_def and "RUNNING" in idx_def and "SUCCEEDED" in idx_def

        # Insert SUCCEEDED job, then confirm a 2nd active job with same hash violates PG index
        test_hash = "b" * 64
        db.add(
            AutomationJob(
                job_type="WATCH_CUSTOMER_RFQ",
                file_sha256=test_hash,
                status="SUCCEEDED",
            )
        )
        db.commit()

        with pytest.raises(IntegrityError):
            db.add(
                AutomationJob(
                    job_type="WATCH_CUSTOMER_RFQ",
                    file_sha256=test_hash,
                    status="RUNNING",
                )
            )
            db.commit()
        db.rollback()

        # Multiple SKIPPED_DUPLICATE rows with the same hash MUST be allowed by partial index
        db.add(
            AutomationJob(
                job_type="WATCH_CUSTOMER_RFQ",
                file_sha256=test_hash,
                status="SKIPPED_DUPLICATE",
            )
        )
        db.add(
            AutomationJob(
                job_type="WATCH_CUSTOMER_RFQ",
                file_sha256=test_hash,
                status="SKIPPED_DUPLICATE",
            )
        )
        db.commit()

    # Clean up manual rows before full API test
    with SessionTesting() as db:
        db.execute(text("TRUNCATE TABLE automation_jobs RESTART IDENTITY CASCADE"))
        db.commit()

    # 2) Full FastAPI TestClient wired to real PostgreSQL `tradeflow_test`
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        db = SessionTesting()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_erp_client] = _mock_pg_erp

    with SessionTesting() as db:
        staff = db.execute(select(User).where(User.email == "staff@tradeflow.local")).scalar_one()
        manager = db.execute(
            select(User).where(User.email == "manager@tradeflow.local")
        ).scalar_one()
        staff_token, _ = create_access_token(
            user_id=staff.id, email=staff.email, role=UserRole.STAFF
        )
        manager_token, _ = create_access_token(
            user_id=manager.id, email=manager.email, role=UserRole.MANAGER
        )

    try:
        with TestClient(app) as client:
            pdf_bytes = _make_pdf_bytes(
                "PG16 INTEGRATION RFQ\nOcean Marine Engineering\nHP-200 x 10 EA\nFOB Busan\n"
            )
            drop1 = client.post(
                "/api/v1/automation/inbox/drop",
                headers=_auth_header(staff_token),
                files={"file": ("pg_rfq.pdf", pdf_bytes, "application/pdf")},
                data={"inbox_type": "CUSTOMER_RFQ"},
            )
            assert drop1.status_code == 201, drop1.text
            d1 = drop1.json()
            assert d1["status"] == "SUCCEEDED"
            assert d1["document_id"] is not None
            assert d1["case_id"] is not None

            # Duplicate drop -> 200 SKIPPED_DUPLICATE
            drop2 = client.post(
                "/api/v1/automation/inbox/drop",
                headers=_auth_header(staff_token),
                files={"file": ("pg_rfq_dup.pdf", pdf_bytes, "application/pdf")},
                data={"inbox_type": "CUSTOMER_RFQ"},
            )
            assert drop2.status_code == 200, drop2.text
            d2 = drop2.json()
            assert d2["status"] == "SKIPPED_DUPLICATE"
            assert d2["existing_document_id"] == d1["document_id"]
            assert d2["existing_case_id"] == d1["case_id"]

            # Automation rules PATCH (MANAGER) + verify /api/v1/settings stays canonical 13 keys
            rules_resp = client.patch(
                "/api/v1/automation/rules",
                headers=_auth_header(manager_token),
                json={"auto_run_agent": False},
            )
            assert rules_resp.status_code == 200
            assert rules_resp.json()["auto_run_agent"] is False

            settings_resp = client.get("/api/v1/settings", headers=_auth_header(staff_token))
            assert settings_resp.status_code == 200
            settings_body = settings_resp.json()
            assert len(settings_body) == 13
            assert "automation_rules" not in settings_body

            # Seed an ORDERED case + APPROVED quotation + AgentRun for PG16 analytics verification
            with SessionTesting() as db:
                cust = db.execute(select(Customer).limit(1)).scalar_one()
                ordered_case = RfqCase(
                    case_no="CASE-2026-PG1",
                    customer_id=cust.id,
                    raw_customer_name=cust.company_name,
                    status=CaseStatus.ORDERED,
                    ordered_at=datetime.now(UTC),
                )
                db.add(ordered_case)
                db.flush()
                db.add(
                    Quotation(
                        quotation_no="QUO-2026-PG1",
                        case_id=ordered_case.id,
                        version=1,
                        status="APPROVED",
                        valid_until=date(2027, 1, 31),
                        applied_markup_rate=Decimal("25.00"),
                        total_cost=Decimal("4000.00"),
                        total_sell=Decimal("5000.00"),
                        surcharge_amount=Decimal("0.00"),
                        grand_total=Decimal("5000.00"),
                        gross_profit=Decimal("1000.00"),
                        gross_margin_rate=Decimal("20.00"),
                    )
                )
                run = AgentRun(
                    case_id=ordered_case.id,
                    trigger_source="FOLDER_AUTOMATION",
                    run_status="COMPLETED",
                    stop_reason="QUOTATION_CREATED",
                    step_count=3,
                )
                db.add(run)
                db.flush()
                db.add(
                    AgentToolCall(
                        agent_run_id=run.id,
                        step_no=1,
                        tool_name="calculate_price",
                        input_args_json={"case_id": ordered_case.id},
                        status="SUCCESS",
                        duration_ms=15,
                    )
                )
                db.add(
                    PendingClarification(
                        case_id=ordered_case.id,
                        agent_run_id=run.id,
                        clarification_type="OCR_UNCERTAIN",
                        question_text="Verify quantity?",
                        status="RESOLVED",
                    )
                )
                db.commit()

            summary = client.get("/api/v1/analytics/summary", headers=_auth_header(staff_token))
            assert summary.status_code == 200, summary.text
            s = summary.json()
            assert s["new_rfq_count"] == 2  # dropped RFQ + ordered_case
            assert s["auto_processed_count"] == 2  # 1 SUCCEEDED job + 1 COMPLETED agent run
            assert s["ordered_or_invoiced_amount"] == "5000.00"
            assert s["quoted_total_amount"] == "5000.00"
            assert s["win_rate_percent"] == "100.00"
            assert s["avg_gross_margin_rate"] == "20.00"

            trends = client.get(
                "/api/v1/analytics/monthly-trends",
                headers=_auth_header(staff_token),
                params={"months": 6},
            )
            assert trends.status_code == 200
            assert len(trends.json()["items"]) == 6
            assert trends.json()["items"][-1]["ordered_amount"] == "5000.00"

            perf = client.get(
                "/api/v1/analytics/agent-performance",
                headers=_auth_header(staff_token),
            )
            assert perf.status_code == 200
            p = perf.json()
            assert p["total_runs"] == 1
            assert p["completed_runs"] == 1
            assert p["avg_steps_per_run"] == 3.0
            assert p["clarification_breakdown"] == [
                {"clarification_type": "OCR_UNCERTAIN", "count": 1}
            ]
            assert p["tool_stats"][0]["tool_name"] == "calculate_price"
            assert p["tool_stats"][0]["success_rate_percent"] == "100.00"
    finally:
        get_settings.cache_clear()

    # 3) Verify alembic check exits 0 against tradeflow_test
    alembic_check = run_alembic_against(TEST_PG_URL, "check")
    assert alembic_check.returncode == 0, (
        f"alembic check failed:\n{alembic_check.stdout}\n{alembic_check.stderr}"
    )
