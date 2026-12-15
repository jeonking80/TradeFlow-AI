"""Healthcheck and schema registration tests."""

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

import app.models  # noqa: F401
from app.db import Base
from app.routers import health as health_router


def test_healthcheck_connected(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(health_router, "_check_mock_erp", lambda _url: "connected")

    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "database": "connected",
        "mock_erp": "connected",
    }
    assert resp.headers.get("X-Request-ID")


def test_healthcheck_degraded_when_mock_erp_unreachable(
    client: TestClient,
    monkeypatch: MonkeyPatch,
) -> None:
    monkeypatch.setattr(health_router, "_check_mock_erp", lambda _url: "degraded")

    resp = client.get("/api/v1/health", headers={"X-Request-ID": "req_custom_trace"})
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "database": "connected",
        "mock_erp": "degraded",
    }
    assert resp.headers["X-Request-ID"] == "req_custom_trace"


def test_all_24_tradeflow_tables_registered_in_metadata() -> None:
    expected_tables = {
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
        "quotations",
        "quotation_items",
        "purchase_orders",
        "purchase_order_items",
        "commercial_invoices",
        "agent_runs",
        "agent_tool_calls",
        "pending_clarifications",
        "email_drafts",
        "knowledge_documents",
        "knowledge_chunks",
        "rag_query_audit_logs",
        "erp_sync_logs",
        "automation_jobs",
        "system_settings",
    }
    assert expected_tables == set(Base.metadata.tables.keys())
    srfq_cols = set(Base.metadata.tables["supplier_rfqs"].columns.keys())
    assert "sent_confirmed_by" in srfq_cols
    assert "sent_confirmed_at" in srfq_cols

    from sqlalchemy import CHAR

    from app.config import Settings
    from app.models.enums import ClarificationType, SupplierRfqStatus

    for table_name in ("documents", "knowledge_documents", "automation_jobs"):
        col_type = Base.metadata.tables[table_name].c.file_sha256.type
        assert isinstance(col_type, CHAR)
        assert col_type.length == 64

    # Condition 1: product_trade_meta does NOT have default_markup_rate
    trade_meta_cols = set(Base.metadata.tables["product_trade_meta"].columns.keys())
    assert "default_markup_rate" not in trade_meta_cols

    # Condition 2: agent_runs HAS resumed_from_run_id and its index
    agent_runs_table = Base.metadata.tables["agent_runs"]
    assert "resumed_from_run_id" in set(agent_runs_table.columns.keys())
    assert "idx_agent_runs_resumed_from" in {idx.name for idx in agent_runs_table.indexes}

    # Condition 3: ClarificationType excludes SUPPLIER_QUOTE_OVERDUE;
    # SupplierRfqStatus keeps OVERDUE
    assert "SUPPLIER_QUOTE_OVERDUE" not in {member.value for member in ClarificationType}
    assert len(ClarificationType) == 7
    assert SupplierRfqStatus.OVERDUE == "OVERDUE"
    assert "OVERDUE" in {member.value for member in SupplierRfqStatus}

    # Embedding model default is gemini-embedding-2 (768d)
    fresh_settings = Settings(_env_file=None)
    assert fresh_settings.gemini_embedding_model == "gemini-embedding-2"
    assert fresh_settings.gemini_embedding_dim == 768
