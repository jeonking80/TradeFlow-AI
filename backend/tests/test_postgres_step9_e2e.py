"""Real PostgreSQL 16 STEP 9 E2E integration tests against isolated `tradeflow_test`.

Verifies on live PostgreSQL 16 + pgvector (honoring `REQUIRE_PG_TESTS=1`):
1. `alembic check` exits 0 on head revision `0002_security_hardening` with all 25
   application tables present in `tradeflow_test`.
2. S3 `RESTRICTED` confidentiality blocking (`422 RESTRICTED_DOCUMENT_BLOCKED`)
   before disk write, DB insert, or embedding call.
3. S2 PII masking + real `pgvector` RAG citation retrieval + S4 `rag_query_audit_logs`
   persistence with masked email/phone in DB (`MANAGER`-only audit log listing).
4. `uq_automation_jobs_active_hash` partial unique index deduplication via Web Dropzone
   (`201 SUCCEEDED` + `200 SKIPPED_DUPLICATE`).
5. Fail-closed `confirm_case_order` returning `503 ERP_UNAVAILABLE` when Mock ERP
   inventory reservation is unreachable, preserving `APPROVED` status and recording a
   `FAILED` `INVENTORY_CHECK` `erp_sync_logs` row.
6. Development `tradeflow` DB remains 100% untouched before and after the test run.
"""

from __future__ import annotations

import os
from collections.abc import Generator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.core.security import create_access_token
from app.db import get_db
from app.main import create_app
from app.models.cases import RfqCase, RfqCaseItem
from app.models.enums import CaseStatus, UserRole
from app.models.master import Customer, ProductCache, User
from app.models.operations import (
    ErpSyncLog,
    KnowledgeChunk,
    KnowledgeDocument,
    RagQueryAuditLog,
)
from app.models.trade_docs import Quotation
from app.services.erp_client import get_erp_client
from app.services.rag_service import get_embedding_driver, get_rag_answer_driver
from tests.pg_test_utils import (
    ensure_postgres_or_skip_or_fail,
    ensure_test_database_ready,
    resolve_test_pg_url,
    run_alembic_against,
    truncate_and_reseed,
)
from tests.test_step8_erp_sync import StatefulMockErpHarness
from tests.test_step9_security_hardening import SpyEchoAnswerDriver, SpyEmbeddingDriver

TEST_PG_URL = resolve_test_pg_url()
DEV_PG_URL = (
    os.environ.get("TRADEFLOW_DB_URL")
    or "postgresql+psycopg://tradeflow:tradeflow_dev_pw@localhost:5432/tradeflow"
)

EXPECTED_APP_TABLES: frozenset[str] = frozenset(
    {
        "users",
        "customers",
        "products_cache",
        "product_trade_meta",
        "rfq_cases",
        "rfq_case_items",
        "documents",
        "supplier_rfqs",
        "supplier_quotes",
        "supplier_quote_items",
        "agent_runs",
        "agent_tool_calls",
        "pending_clarifications",
        "email_drafts",
        "quotations",
        "quotation_items",
        "purchase_orders",
        "purchase_order_items",
        "commercial_invoices",
        "erp_sync_logs",
        "automation_jobs",
        "knowledge_documents",
        "knowledge_chunks",
        "rag_query_audit_logs",
        "system_settings",
    }
)


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_pdf_bytes(text_body: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), text_body, fontsize=11)
    raw = bytes(doc.tobytes())
    doc.close()
    return raw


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
                "erp_sync_logs",
                "knowledge_documents",
                "rag_query_audit_logs",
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


@pytest.fixture(scope="module")
def pg_step9_env() -> Generator[tuple[sessionmaker[Session], dict[str, int]], None, None]:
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
            f"Dev `tradeflow` DB was mutated during STEP 9 PG tests! "
            f"before={dev_before} after={dev_after}"
        )


def test_postgres_step9_schema_security_rag_dedup_and_fail_closed_erp(
    pg_step9_env: tuple[sessionmaker[Session], dict[str, int]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end PG16 verification: alembic 0002, S2/S3/S4, pgvector, dedup, fail-closed ERP."""
    SessionTesting, _dev_before = pg_step9_env
    truncate_and_reseed(SessionTesting, db_url=TEST_PG_URL)

    # ------------------------------------------------------------------
    # 1) Verify Alembic head `0002_security_hardening`, `alembic check` exit 0, & 25 tables
    # ------------------------------------------------------------------
    current_proc = run_alembic_against(TEST_PG_URL, "current")
    assert current_proc.returncode == 0, current_proc.stderr
    assert "0002_security_hardening" in current_proc.stdout

    check_proc = run_alembic_against(TEST_PG_URL, "check")
    assert check_proc.returncode == 0, (
        f"alembic check failed on tradeflow_test:\n{check_proc.stdout}\n{check_proc.stderr}"
    )

    with SessionTesting() as db:
        table_rows = list(
            db.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
                )
            ).scalars()
        )
        assert len(table_rows) == 25, (
            f"Expected 25 app tables, found {len(table_rows)}: {sorted(table_rows)}"
        )
        assert set(table_rows) == EXPECTED_APP_TABLES

    # ------------------------------------------------------------------
    # 2) Wire FastAPI TestClient to real PostgreSQL `tradeflow_test`
    # ------------------------------------------------------------------
    storage_dir = (tmp_path / "pg_step9_uploads").resolve()
    monkeypatch.setenv("STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    erp_harness = StatefulMockErpHarness()
    spy_embed = SpyEmbeddingDriver(dim=768, query_similarity=0.91)
    spy_answer = SpyEchoAnswerDriver(
        reply_builder=lambda _prompt: (
            "신규 거래처 기본 결제 조건은 선금 30%입니다. "
            "담당자 [EMAIL_1] / [PHONE_1]로 확인하세요."
        )
    )

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        db = SessionTesting()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_erp_client] = erp_harness.build_client
    app.dependency_overrides[get_embedding_driver] = lambda: spy_embed
    app.dependency_overrides[get_rag_answer_driver] = lambda: spy_answer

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

    staff_h = _auth_header(staff_token)
    mgr_h = _auth_header(manager_token)

    try:
        with TestClient(app) as client:
            # ----------------------------------------------------------
            # 3) S3: RESTRICTED knowledge upload -> 422 RESTRICTED_DOCUMENT_BLOCKED
            # ----------------------------------------------------------
            restricted_resp = client.post(
                "/api/v1/knowledge/documents",
                headers=mgr_h,
                files={
                    "file": (
                        "top_secret_margin_table.pdf",
                        _make_pdf_bytes("RESTRICTED EXECUTIVE MARGIN MATRIX"),
                        "application/pdf",
                    )
                },
                data={
                    "title": "Executive Margin Matrix",
                    "category": "SALES_POLICY",
                    "confidentiality_level": "RESTRICTED",
                },
            )
            assert restricted_resp.status_code == 422, restricted_resp.text
            assert restricted_resp.json()["code"] == "RESTRICTED_DOCUMENT_BLOCKED"
            assert len(spy_embed.calls) == 0
            with SessionTesting() as db:
                assert int(db.execute(select(func.count(KnowledgeDocument.id))).scalar_one()) == 0
                assert int(db.execute(select(func.count(KnowledgeChunk.id))).scalar_one()) == 0

            # ----------------------------------------------------------
            # 4) Index INTERNAL policy PDF into real pgvector + S2 PII masking + S4 audit logs
            # ----------------------------------------------------------
            policy_pdf = _make_pdf_bytes(
                "TradeFlow Overseas Sales Policy\n"
                "Section 3.1: New overseas customers require 30% Advance, 70% Prior to Shipment.\n"
                "Minimum gross margin threshold is 15.00%.\n"
            )
            upload_resp = client.post(
                "/api/v1/knowledge/documents",
                headers=mgr_h,
                files={"file": ("overseas_sales_policy.pdf", policy_pdf, "application/pdf")},
                data={
                    "title": "Overseas Sales Policy",
                    "category": "SALES_POLICY",
                    "confidentiality_level": "INTERNAL",
                },
            )
            assert upload_resp.status_code == 201, upload_resp.text
            kdoc_body = upload_resp.json()
            assert kdoc_body["confidentiality_level"] == "INTERNAL"
            assert kdoc_body["chunk_count"] >= 1

            raw_email = "buyer.kim@oceanmarine.example"
            raw_phone = "+65-6000-1001"
            query_resp = client.post(
                "/api/v1/knowledge/query",
                headers=staff_h,
                json={
                    "question": (
                        f"신규 거래처 결제 조건을 알려줘. 문의: {raw_email}, 전화 {raw_phone}"
                    ),
                    "category": "SALES_POLICY",
                },
            )
            assert query_resp.status_code == 200, query_resp.text
            q_body = query_resp.json()
            assert q_body["has_sufficient_evidence"] is True
            assert len(q_body["citations"]) >= 1
            assert q_body["citations"][0]["document_title"] == "Overseas Sales Policy"
            assert q_body["citations"][0]["page_number"] == 1
            # Answer restored raw PII for authenticated internal user
            assert raw_email in q_body["answer"]
            assert raw_phone in q_body["answer"]

            # External embedding & LLM drivers NEVER saw raw email or phone
            embed_query_calls = [c for c in spy_embed.calls if c["task_type"] == "RETRIEVAL_QUERY"]
            assert len(embed_query_calls) == 1
            assert raw_email not in embed_query_calls[0]["texts"][0]
            assert raw_phone not in embed_query_calls[0]["texts"][0]
            assert "[EMAIL_1]" in embed_query_calls[0]["texts"][0]
            assert "[PHONE_1]" in embed_query_calls[0]["texts"][0]

            assert len(spy_answer.calls) == 1
            assert raw_email not in spy_answer.calls[0]["prompt"]
            assert raw_phone not in spy_answer.calls[0]["prompt"]

            # S4: Verify rag_query_audit_logs in PG stores masked email/phone only
            with SessionTesting() as db:
                audit_rows = list(db.execute(select(RagQueryAuditLog)).scalars())
                assert len(audit_rows) == 1
                audit = audit_rows[0]
                assert audit.source == "KNOWLEDGE_API"
                assert raw_email not in audit.masked_question
                assert raw_phone not in audit.masked_question
                assert "[EMAIL_1]" in audit.masked_question
                assert "[PHONE_1]" in audit.masked_question
                assert audit.pii_redaction_count >= 2
                assert audit.has_sufficient_evidence is True
                assert audit.citation_count >= 1

            # Audit logs API: STAFF -> 403, MANAGER -> 200 with masked_question
            assert client.get("/api/v1/knowledge/audit-logs", headers=staff_h).status_code == 403
            audit_api = client.get("/api/v1/knowledge/audit-logs", headers=mgr_h)
            assert audit_api.status_code == 200, audit_api.text
            audit_items = audit_api.json()["items"]
            assert len(audit_items) == 1
            assert raw_email not in audit_items[0]["masked_question"]
            assert raw_phone not in audit_items[0]["masked_question"]

            # ----------------------------------------------------------
            # 5) uq_automation_jobs_active_hash Deduplication on PG16
            # ----------------------------------------------------------
            rfq_pdf = _make_pdf_bytes(
                "PG16 STEP 9 RFQ\nOcean Marine Engineering\nSG-300 x 10 EA\nFOB Busan\n"
            )
            drop1 = client.post(
                "/api/v1/automation/inbox/drop",
                headers=staff_h,
                files={"file": ("pg9_rfq.pdf", rfq_pdf, "application/pdf")},
                data={"inbox_type": "CUSTOMER_RFQ", "auto_run_agent": "false"},
            )
            assert drop1.status_code == 201, drop1.text
            d1 = drop1.json()
            assert d1["status"] == "SUCCEEDED"

            drop2 = client.post(
                "/api/v1/automation/inbox/drop",
                headers=staff_h,
                files={"file": ("pg9_rfq_dup.pdf", rfq_pdf, "application/pdf")},
                data={"inbox_type": "CUSTOMER_RFQ", "auto_run_agent": "false"},
            )
            assert drop2.status_code == 200, drop2.text
            d2 = drop2.json()
            assert d2["status"] == "SKIPPED_DUPLICATE"
            assert d2["existing_document_id"] == d1["document_id"]
            assert d2["existing_case_id"] == d1["case_id"]

            # ----------------------------------------------------------
            # 6) Fail-Closed confirm_case_order -> 503 ERP_UNAVAILABLE
            # ----------------------------------------------------------
            with SessionTesting() as db:
                cust = db.execute(
                    select(Customer).where(Customer.company_name == "Ocean Marine Engineering")
                ).scalar_one()
                sg300 = db.execute(
                    select(ProductCache).where(ProductCache.part_number == "SG-300")
                ).scalar_one()

                approved_case = RfqCase(
                    case_no="CASE-2026-PGFC1",
                    customer_id=cust.id,
                    raw_customer_name=cust.company_name,
                    status=CaseStatus.APPROVED,
                    incoterms="FOB Busan",
                )
                db.add(approved_case)
                db.flush()
                db.add(
                    RfqCaseItem(
                        case_id=approved_case.id,
                        line_no=1,
                        raw_product_name=sg300.product_name,
                        raw_part_number=sg300.part_number,
                        product_cache_id=sg300.id,
                        quantity=10,
                        unit="EA",
                        fulfillment_source="INVENTORY",
                        confirmed_unit_cost=Decimal("18.00"),
                    )
                )
                db.add(
                    Quotation(
                        quotation_no="QUO-2026-PGFC1",
                        case_id=approved_case.id,
                        version=1,
                        status="APPROVED",
                        valid_until=date(2027, 3, 31),
                        applied_markup_rate=Decimal("25.00"),
                        total_cost=Decimal("180.00"),
                        total_sell=Decimal("225.00"),
                        surcharge_amount=Decimal("0.00"),
                        grand_total=Decimal("225.00"),
                        gross_profit=Decimal("45.00"),
                        gross_margin_rate=Decimal("20.00"),
                    )
                )
                db.commit()
                fc_case_id = approved_case.id

            erp_harness.offline_inventory_reserve = True
            fail_resp = client.post(
                f"/api/v1/cases/{fc_case_id}/confirm-order",
                headers=staff_h,
            )
            assert fail_resp.status_code == 503, fail_resp.text
            assert fail_resp.json()["code"] == "ERP_UNAVAILABLE"

            # Verify fail-closed: case stayed APPROVED and FAILED INVENTORY_CHECK log persisted
            with SessionTesting() as db:
                reloaded_case = db.execute(
                    select(RfqCase).where(RfqCase.id == fc_case_id)
                ).scalar_one()
                assert reloaded_case.status == CaseStatus.APPROVED
                assert reloaded_case.ordered_at is None

                sync_log = db.execute(
                    select(ErpSyncLog).where(
                        ErpSyncLog.sync_type == "INVENTORY_CHECK",
                        ErpSyncLog.entity_id == fc_case_id,
                    )
                ).scalar_one()
                assert sync_log.status == "FAILED"
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
