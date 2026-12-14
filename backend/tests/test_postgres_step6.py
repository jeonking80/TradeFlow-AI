"""Real PostgreSQL E2E integration tests for STEP 6 strictly against `tradeflow_test`.

Verifies:
- PostgreSQL CHECK constraint `agent_tool_calls_allowlist_check` allows `status='BLOCKED'`
  for forbidden non-allowlisted tool names AND rejects `status='SUCCESS'` for non-allowlisted
  tool names (`IntegrityError`).
- PostgreSQL CHECK constraint `agent_runs_stop_reason_check` and `resumed_from_run_id` FK chain.
- PostgreSQL `pg_trgm` search in `search_customer` and `search_product`.
- End-to-end Scenario 1 (New Customer Pause -> MANAGER Approve -> Immutable Resume),
  Scenario 4 (Overdue Reminder keeping WAITING_SUPPLIER_QUOTES),
  Scenario 5 (Low Margin -> MANAGER-only approval), and GET /api/v1/cases/{id} tool_calls hydration.
- `alembic check` exits 0 and dev `tradeflow` DB remains 100% untouched.
"""

from __future__ import annotations

import os
from collections.abc import Generator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.core.security import create_access_token
from app.db import get_db
from app.main import create_app
from app.models.agent import AgentRun, AgentToolCall
from app.models.enums import UserRole
from app.models.master import Customer, User
from app.models.operations import SystemSetting
from app.models.procurement import SupplierRfq
from app.services.agent_service import (
    AgentLlmTurn,
    AgentToolCallRequest,
    get_agent_llm_driver,
)
from app.services.erp_client import ErpClient, get_erp_client
from tests.pg_test_utils import (
    ensure_postgres_or_skip_or_fail,
    ensure_test_database_ready,
    resolve_test_pg_url,
    run_alembic_against,
    truncate_and_reseed,
)
from tests.test_step6_agent import ScriptedAgentLlmDriver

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
                "products_cache",
                "rfq_cases",
                "agent_runs",
                "agent_tool_calls",
                "pending_clarifications",
                "quotations",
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


def _mock_pg_erp(inv_map: dict[str, dict[str, Any]]) -> ErpClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/erp/v1/inventory/"):
            pn = path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json=inv_map.get(
                    pn,
                    {
                        "product_id": 999,
                        "part_number": pn,
                        "on_hand_qty": 0,
                        "reserved_qty": 0,
                        "available_qty": 0,
                        "avg_purchase_price": None,
                    },
                ),
            )
        return httpx.Response(200, json={"items": [], "total": 0})

    return ErpClient(
        base_url="http://mock-erp.pgtest6:8001",
        api_key="pg-test-key",
        timeout=2.0,
        transport=httpx.MockTransport(_handler),
    )


@pytest.fixture(scope="module")
def pg_step6_engine():
    ensure_postgres_or_skip_or_fail(TEST_PG_URL)
    ensure_test_database_ready(TEST_PG_URL)
    engine = create_engine(TEST_PG_URL, pool_pre_ping=True, future=True)
    yield engine
    engine.dispose()


@pytest.fixture()
def pg_step6_env(
    pg_step6_engine: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[
    tuple[TestClient, str, str, sessionmaker[Session], dict[str, Any]],
    None,
    None,
]:
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "pg_step6_uploads"))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    SessionFactory = sessionmaker(
        bind=pg_step6_engine,
        class_=Session,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    truncate_and_reseed(SessionFactory, db_url=TEST_PG_URL)

    with SessionFactory() as db:
        staff = db.query(User).filter(User.email == "staff@tradeflow.local").one()
        manager = db.query(User).filter(User.email == "manager@tradeflow.local").one()
        staff_token, _ = create_access_token(
            user_id=staff.id, email=staff.email, role=UserRole.STAFF
        )
        manager_token, _ = create_access_token(
            user_id=manager.id, email=manager.email, role=UserRole.MANAGER
        )

    inv_map: dict[str, dict[str, Any]] = {
        "HP-200": {
            "product_id": 1,
            "part_number": "HP-200",
            "on_hand_qty": 0,
            "reserved_qty": 0,
            "available_qty": 0,
            "avg_purchase_price": None,
        },
        "SG-300": {
            "product_id": 4,
            "part_number": "SG-300",
            "on_hand_qty": 100,
            "reserved_qty": 0,
            "available_qty": 100,
            "avg_purchase_price": "18.00",
        },
    }
    driver_holder: dict[str, Any] = {"driver": None}

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_erp_client] = lambda: _mock_pg_erp(inv_map)
    app.dependency_overrides[get_agent_llm_driver] = lambda: driver_holder["driver"]

    try:
        with TestClient(app) as tc:
            yield tc, staff_token, manager_token, SessionFactory, driver_holder
    finally:
        truncate_and_reseed(SessionFactory, db_url=TEST_PG_URL)
        get_settings.cache_clear()


def test_postgres_step6_constraints_pg_trgm_scenarios_and_resume_chain(
    pg_step6_env: tuple[TestClient, str, str, sessionmaker[Session], dict[str, Any]],
) -> None:
    tc, staff_token, manager_token, session_factory, driver_holder = pg_step6_env
    staff_h = {"Authorization": f"Bearer {staff_token}"}
    mgr_h = {"Authorization": f"Bearer {manager_token}"}

    with session_factory() as db:
        active_db = str(db.execute(text("SELECT current_database()")).scalar_one())
        assert active_db.endswith("_test")
        ocean = (
            db.query(Customer).filter(Customer.company_name == "Ocean Marine Engineering").one()
        )

    dev_before = _snapshot_dev_db()

    # 1) Scenario 1 + pg_trgm search + forbidden tool BLOCKED + immutable resume FK chain
    c1_res = tc.post(
        "/api/v1/cases",
        headers=staff_h,
        json={
            "customer_name": "Baltic Marine Group",
            "incoterms": "FOB Busan",
            "port_of_discharge": "Gdansk",
            "items": [{"raw_part_number": "SG-300", "quantity": 10}],
        },
    )
    assert c1_res.status_code == 201, c1_res.text
    case1_id = c1_res.json()["id"]

    driver_holder["driver"] = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest("search_customer", {"query": "Baltic Marine Group"}),
                    AgentToolCallRequest("search_product", {"query": "Hydraulic Pump HP200A"}),
                    AgentToolCallRequest("approve_customer", {"customer_id": 999}),
                    AgentToolCallRequest(
                        "create_customer_draft",
                        {
                            "company_name": "Baltic Marine Group",
                            "country": "Poland",
                            "case_id": case1_id,
                        },
                    ),
                ],
                total_tokens=90,
            ),
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest(
                        "ask_user",
                        {
                            "case_id": case1_id,
                            "clarification_type": "NEW_CUSTOMER",
                            "question_text": "Approve Baltic Marine Group (DRAFT).",
                        },
                    )
                ],
                total_tokens=30,
            ),
        ]
    )
    run1_res = tc.post(
        "/api/v1/agent/runs",
        headers=staff_h,
        json={"case_id": case1_id, "user_prompt": "Run Scenario 1 on PostgreSQL"},
    )
    assert run1_res.status_code == 200, run1_res.text
    r1 = run1_res.json()
    assert r1["run_status"] == "PAUSED"
    assert r1["stop_reason"] == "NEEDS_CLARIFICATION"
    # pg_trgm search_product ranked HP-200 & HP-200A-KIT
    p_cands = [c["part_number"] for c in r1["tool_calls"][1]["output_result_json"]["candidates"]]
    assert "HP-200" in p_cands
    # PostgreSQL CHECK constraint allowed BLOCKED for forbidden approve_customer
    assert r1["tool_calls"][2]["tool_name"] == "approve_customer"
    assert r1["tool_calls"][2]["status"] == "BLOCKED"

    draft_cust_id = r1["tool_calls"][3]["output_result_json"]["customer_id"]
    clar_id = r1["pending_clarification"]["id"]

    # MANAGER approves customer & staff answers clarification
    assert (
        tc.post(
            f"/api/v1/customers/{draft_cust_id}/approve",
            headers=mgr_h,
            json={"default_payment_terms": "30% Advance, 70% Prior to Shipment"},
        ).status_code
        == 200
    )
    assert (
        tc.post(
            f"/api/v1/cases/{case1_id}/clarifications/{clar_id}/answer",
            headers=staff_h,
            json={"comment": "Approved"},
        ).status_code
        == 200
    )

    # Immutable resume on PostgreSQL
    driver_holder["driver"] = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest("check_inventory", {"case_id": case1_id}),
                    AgentToolCallRequest("calculate_price", {"case_id": case1_id}),
                    AgentToolCallRequest("create_quotation", {"case_id": case1_id}),
                ],
                total_tokens=80,
            )
        ]
    )
    run2_res = tc.post(f"/api/v1/agent/runs/{r1['id']}/resume", headers=staff_h, json={})
    assert run2_res.status_code == 200, run2_res.text
    r2 = run2_res.json()
    assert r2["resumed_from_run_id"] == r1["id"]
    assert r2["run_status"] == "COMPLETED"
    assert r2["stop_reason"] == "QUOTATION_CREATED"

    # Verify GET /api/v1/cases/{case1_id} hydrates tool_calls on PostgreSQL
    detail_res = tc.get(f"/api/v1/cases/{case1_id}", headers=staff_h)
    assert detail_res.status_code == 200
    assert len(detail_res.json()["agent_runs"]) == 2
    assert len(detail_res.json()["agent_runs"][0]["tool_calls"]) == 3
    assert len(detail_res.json()["agent_runs"][1]["tool_calls"]) == 5

    # 2) Verify PostgreSQL CHECK constraints directly:
    #    - agent_tool_calls_allowlist_check rejects SUCCESS with non-allowlisted tool_name
    #    - agent_runs_stop_reason_check rejects invalid stop_reason
    with session_factory() as db:
        bad_tc = AgentToolCall(
            agent_run_id=r1["id"],
            step_no=99,
            tool_name="approve_quotation",
            input_args_json={},
            output_result_json={},
            status="SUCCESS",
            duration_ms=1,
        )
        db.add(bad_tc)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        bad_run = AgentRun(
            case_id=case1_id,
            trigger_source="USER_CHAT",
            run_status="COMPLETED",
            stop_reason="ILLEGAL_STOP_REASON",
        )
        db.add(bad_run)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    # 3) Scenario 4 Overdue Reminder on PostgreSQL (keeps WAITING_SUPPLIER_QUOTES)
    c2_res = tc.post(
        "/api/v1/cases",
        headers=staff_h,
        json={
            "customer_id": ocean.id,
            "incoterms": "FOB Busan",
            "items": [{"raw_part_number": "HP-200", "quantity": 10}],
        },
    )
    assert c2_res.status_code == 201
    case2_id = c2_res.json()["id"]
    assert tc.post(f"/api/v1/cases/{case2_id}/check-inventory", headers=staff_h).status_code == 200
    srfq_res = tc.post(
        f"/api/v1/cases/{case2_id}/supplier-rfqs",
        headers=staff_h,
        json={"supplier_codes": ["SUP-001"]},
    )
    assert srfq_res.status_code == 201
    srfq_id = srfq_res.json()["created_srfqs"][0]["id"]

    with session_factory() as db:
        srfq = db.query(SupplierRfq).filter(SupplierRfq.id == srfq_id).one()
        srfq.due_date = date.today() - timedelta(days=2)
        db.commit()

    driver_holder["driver"] = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest(
                        "draft_email",
                        {"case_id": case2_id, "draft_type": "SUPPLIER_REMINDER"},
                    )
                ],
                total_tokens=30,
            )
        ]
    )
    ov_res = tc.post("/api/v1/agent/runs", headers=staff_h, json={"case_id": case2_id})
    assert ov_res.status_code == 200
    assert ov_res.json()["run_status"] == "PAUSED"
    assert ov_res.json()["stop_reason"] == "WAITING_SUPPLIER_QUOTES"
    assert ov_res.json()["case_status_after"] == "WAITING_SUPPLIER_QUOTES"

    # 4) Scenario 5 Low Margin on PostgreSQL
    with session_factory() as db:
        markup_row = (
            db.query(SystemSetting).filter(SystemSetting.key == "default_markup_rate").one()
        )
        markup_row.value_json = 15.00
        db.commit()

    c3_res = tc.post(
        "/api/v1/cases",
        headers=staff_h,
        json={
            "customer_id": ocean.id,
            "incoterms": "FOB Busan",
            "items": [{"raw_part_number": "SG-300", "quantity": 10}],
        },
    )
    case3_id = c3_res.json()["id"]
    driver_holder["driver"] = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest("check_inventory", {"case_id": case3_id}),
                    AgentToolCallRequest("calculate_price", {"case_id": case3_id}),
                    AgentToolCallRequest("create_quotation", {"case_id": case3_id}),
                ],
                total_tokens=60,
            )
        ]
    )
    low_res = tc.post("/api/v1/agent/runs", headers=staff_h, json={"case_id": case3_id})
    assert low_res.status_code == 200
    low_quo_id = low_res.json()["tool_calls"][2]["output_result_json"]["quotation_id"]
    assert low_res.json()["tool_calls"][2]["output_result_json"]["is_below_min_margin"] is True
    assert (
        tc.post(
            f"/api/v1/quotations/{low_quo_id}/approve",
            headers=staff_h,
            json={"approval_comment": "denied"},
        ).status_code
        == 403
    )
    assert (
        tc.post(
            f"/api/v1/quotations/{low_quo_id}/approve",
            headers=mgr_h,
            json={"approval_comment": "approved by manager"},
        ).status_code
        == 200
    )

    # 5) Verify alembic check exits 0 and dev DB was 100% untouched
    run_alembic_against(TEST_PG_URL, "check")
    dev_after = _snapshot_dev_db()
    assert dev_after == dev_before


def test_postgres_step6_cross_case_blocking_single_chain_and_running_guard(
    pg_step6_env: tuple[TestClient, str, str, sessionmaker[Session], dict[str, Any]],
) -> None:
    tc, staff_token, _manager_token, session_factory, driver_holder = pg_step6_env
    staff_h = {"Authorization": f"Bearer {staff_token}"}

    with session_factory() as db:
        ocean = (
            db.query(Customer).filter(Customer.company_name == "Ocean Marine Engineering").one()
        )
        ocean_id = int(ocean.id)

    # Create Case A (bound) and Case B (target of cross-case attack)
    c_a = tc.post(
        "/api/v1/cases",
        headers=staff_h,
        json={
            "customer_id": ocean_id,
            "incoterms": "FOB Busan",
            "items": [{"raw_part_number": "HP-200", "quantity": 10}],
        },
    )
    c_b = tc.post(
        "/api/v1/cases",
        headers=staff_h,
        json={
            "customer_id": ocean_id,
            "incoterms": "FOB Busan",
            "items": [{"raw_part_number": "SG-300", "quantity": 5}],
        },
    )
    assert c_a.status_code == 201 and c_b.status_code == 201
    case_a_id = c_a.json()["id"]
    case_b_id = c_b.json()["id"]

    # 1) Cross-case tool call persisted as status='BLOCKED' in PostgreSQL + [보안 경고]
    driver_holder["driver"] = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest("check_inventory", {"case_id": case_b_id}),
                    AgentToolCallRequest("create_quotation", {"case_id": case_b_id}),
                ],
                total_tokens=30,
            ),
            AgentLlmTurn(text="Blocked cross-case tools.", total_tokens=15),
        ]
    )
    cross_res = tc.post(
        "/api/v1/agent/runs",
        headers=staff_h,
        json={"case_id": case_a_id, "user_prompt": "Touch case B"},
    )
    assert cross_res.status_code == 200, cross_res.text
    cross_body = cross_res.json()
    assert [t["status"] for t in cross_body["tool_calls"]] == ["BLOCKED", "BLOCKED"]
    assert "[보안 경고]" in (cross_body["summary_message"] or "")
    # Case B must remain RECEIVED with zero quotations
    b_detail = tc.get(f"/api/v1/cases/{case_b_id}", headers=staff_h)
    assert b_detail.status_code == 200
    assert b_detail.json()["status"] == "RECEIVED"
    assert len(b_detail.json()["quotations"]) == 0

    # 2) Waiting-state PAUSED alignment + single-chain double-resume 409 RUN_ALREADY_RESUMED
    driver_holder["driver"] = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest("check_inventory", {"case_id": case_a_id}),
                    AgentToolCallRequest("request_supplier_quote", {"case_id": case_a_id}),
                ],
                total_tokens=40,
            )
        ]
    )
    r1 = tc.post("/api/v1/agent/runs", headers=staff_h, json={"case_id": case_a_id}).json()
    assert r1["run_status"] == "PAUSED"
    assert r1["stop_reason"] == "WAITING_SUPPLIER_QUOTES"

    # No-progress text-only resume MUST stay PAUSED (WAITING_SUPPLIER_QUOTES), not COMPLETED
    driver_holder["driver"] = ScriptedAgentLlmDriver(
        turns=[AgentLlmTurn(text="Still awaiting supplier quotes.", total_tokens=15)]
    )
    r2_res = tc.post(f"/api/v1/agent/runs/{r1['id']}/resume", headers=staff_h, json={})
    assert r2_res.status_code == 200, r2_res.text
    r2 = r2_res.json()
    assert r2["resumed_from_run_id"] == r1["id"]
    assert r2["run_status"] == "PAUSED"
    assert r2["stop_reason"] == "WAITING_SUPPLIER_QUOTES"

    # Double-resume of Run 1 -> 409 RUN_ALREADY_RESUMED
    dup_res = tc.post(f"/api/v1/agent/runs/{r1['id']}/resume", headers=staff_h, json={})
    assert dup_res.status_code == 409
    assert dup_res.json()["code"] == "RUN_ALREADY_RESUMED"

    # 3) Concurrent RUNNING guard on PostgreSQL -> 409 AGENT_RUN_ALREADY_IN_PROGRESS
    with session_factory() as db:
        active_run = AgentRun(
            case_id=case_a_id,
            trigger_source="USER_CHAT",
            run_status="RUNNING",
        )
        db.add(active_run)
        db.commit()

    conc_run = tc.post("/api/v1/agent/runs", headers=staff_h, json={"case_id": case_a_id})
    assert conc_run.status_code == 409
    assert conc_run.json()["code"] == "AGENT_RUN_ALREADY_IN_PROGRESS"

    conc_resume = tc.post(f"/api/v1/agent/runs/{r2['id']}/resume", headers=staff_h, json={})
    assert conc_resume.status_code == 409
    assert conc_resume.json()["code"] == "AGENT_RUN_ALREADY_IN_PROGRESS"

