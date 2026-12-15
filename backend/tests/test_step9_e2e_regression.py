"""STEP 9 Full 8-State E2E Lifecycle & Security/RBAC Regression Tests.

Covers:
1. `test_step9_full_8_state_e2e_lifecycle`:
   Drives one virtual marine spare-parts deal through the complete 8-state
   lifecycle (`RECEIVED` -> `NEEDS_CLARIFICATION` -> `RECEIVED` ->
   `WAITING_SUPPLIER_QUOTES` -> `QUOTATION_PENDING_APPROVAL` -> `APPROVED` ->
   `ORDERED` -> `INVOICED`) using FastAPI `TestClient`, an in-process stateful
   Mock ERP harness, and scripted zero-API-key LLM/extraction drivers:
   - Dropzone `POST /api/v1/automation/inbox/drop` (201 SUCCEEDED + 200 SKIPPED_DUPLICATE)
   - AI Agent Pause/Resume (`PRODUCT_MISMATCH` -> `PAUSED (NEEDS_CLARIFICATION)` ->
     human answer -> immutable resume `resumed_from_run_id` -> `check_inventory` ->
     `request_supplier_quote` -> `PAUSED (WAITING_SUPPLIER_QUOTES)`)
   - Two supplier quotes (`Demo Parts Supplier` $3,040 / 21d, `Sample Marine Supply`
     $3,050 / 35d) -> `compare_supplier_quotes` -> human `select_supplier_quote`
     (`purchase_price_recorded_to_erp == False` and 0 Mock ERP price writes)
   - Deterministic quotation (`3040.00 -> 3800.00`, `gross_profit=760.00`,
     `gross_margin_rate=20.00%`), PDF verified via PyMuPDF (HS codes, origins,
     incoterms, `3,800.00` comma-formatted, zero `supplier 21d`), human approval +
     English reply email draft
   - Order confirmation (`APPROVED -> ORDERED`) -> PO creation (`PROCUREMENT` only)
     with Mock ERP 503 fault injected -> `ERP_SYNC_FAILED` -> retry via
     `POST /api/v1/erp/sync-logs/{log_id}/retry` using SAME UUID `idempotency_key` ->
     `ERP_SYNCED` (`ERP-PO-2026-0001`, `purchase_price_recorded_to_erp == True`) ->
     replay `POST /api/v1/purchase-orders/{id}/sync-erp` (`idempotent_replay == True`,
     Mock ERP has exactly 1 PO row and 1 price history row per line)
   - Commercial Invoice (`ORDERED -> INVOICED`) + PyMuPDF verification + terminal
     immutability (`PATCH /cases/{id}`, `POST /cases/{id}/cancel`, `POST /agent/runs`
     all return `409`)
   - Dashboard `GET /api/v1/analytics/summary` & `/monthly-trends` matching exact DB totals
2. `test_step9_auth_and_manager_rbac_matrix`:
   Unauthenticated `401` across all protected API groups + `STAFF` `403` on every
   `MANAGER`-only endpoint.
3. `test_step9_cors_upload_security_and_illegal_transitions`:
   CORS preflight allow/deny, upload security across all 3 upload endpoints (`.exe`/`.sh`
   rejected `422`, path traversal sanitized inside `resolved_storage_dir`, oversize `413`),
   illegal state transition matrix (`409`), and all 11 forbidden human-only AI Agent tools
   permanently `BLOCKED` with zero DB mutations.
"""

from __future__ import annotations

import uuid
from collections.abc import Generator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import InvalidStateTransitionError
from app.core.state_machine import validate_case_transition
from app.db import get_db
from app.main import create_app
from app.models.agent import AgentRun, AgentToolCall
from app.models.cases import Document, RfqCase, RfqCaseItem
from app.models.enums import CaseStatus, UserRole
from app.models.master import Customer, ProductCache, User
from app.models.operations import (
    AutomationJob,
    KnowledgeDocument,
    SystemSetting,
)
from app.models.trade_docs import (
    CommercialInvoice,
    PurchaseOrder,
    Quotation,
)
from app.services.agent_service import (
    AgentLlmTurn,
    AgentToolCallRequest,
    get_agent_llm_driver,
)
from app.services.agent_tools import FORBIDDEN_HUMAN_ONLY_TOOLS
from app.services.erp_client import get_erp_client
from app.services.extraction_service import (
    CustomerRfqExtracted,
    CustomerRfqItemExtracted,
    DocumentExtractionService,
    SupplierQuoteExtracted,
    SupplierQuoteItemExtracted,
    get_extraction_service,
)
from app.services.rag_service import get_embedding_driver, get_rag_answer_driver
from tests.test_step6_agent import ScriptedAgentLlmDriver
from tests.test_step8_erp_sync import StatefulMockErpHarness
from tests.test_step9_security_hardening import SpyEchoAnswerDriver, SpyEmbeddingDriver


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_pdf_bytes(text_body: str) -> bytes:
    """Create a real text-layer PDF in memory using PyMuPDF."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), text_body, fontsize=11)
    raw = bytes(doc.tobytes())
    doc.close()
    return raw


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    """Extract concatenated text from a generated PDF via PyMuPDF."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        return "\n".join(page.get_text("text") for page in doc)
    finally:
        doc.close()


class E2EMockErpHarness(StatefulMockErpHarness):
    """Stateful Mock ERP harness serving suppliers, inventory, POs, prices & fault rules."""

    SUPPLIERS: list[dict[str, Any]] = [
        {
            "id": 1,
            "supplier_code": "SUP-001",
            "supplier_name": "Demo Parts Supplier",
            "country": "Republic of Korea",
            "contact_email": "sales@demoparts.example",
            "default_lead_time_days": 21,
            "is_active": True,
        },
        {
            "id": 2,
            "supplier_code": "SUP-002",
            "supplier_name": "Sample Marine Supply",
            "country": "Republic of Korea",
            "contact_email": "quotes@samplemarine.example",
            "default_lead_time_days": 35,
            "is_active": True,
        },
    ]

    def _handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method.upper() == "GET" and request.url.path == "/erp/v1/suppliers":
            return httpx.Response(
                200,
                json={"items": list(self.SUPPLIERS), "total": len(self.SUPPLIERS)},
            )
        return super()._handle_request(request)


class E2EScriptedExtractor:
    """Zero-API-key structured extractor returning deterministic RFQ & supplier quote data."""

    def extract_customer_rfq(
        self,
        raw_text: str,
        *,
        model_name: str | None = None,
    ) -> CustomerRfqExtracted:
        return CustomerRfqExtracted(
            customer_name="Ocean Marine Engineering",
            contact_email="procurement@oceanmarine.example",
            incoterms="FOB Busan",
            port_of_discharge="Singapore",
            requested_delivery_days=42,
            requested_delivery_text="within 6 weeks after order",
            items=[
                CustomerRfqItemExtracted(
                    line_no=1,
                    raw_description="Hydraulic Pump HP200A",
                    extracted_part_number="HP200A",
                    quantity=10,
                    unit="EA",
                ),
                CustomerRfqItemExtracted(
                    line_no=2,
                    raw_description="Ball Valve BV-150",
                    extracted_part_number="BV-150",
                    quantity=20,
                    unit="EA",
                ),
            ],
        )

    def extract_supplier_quote(
        self,
        raw_text: str,
        *,
        model_name: str | None = None,
    ) -> SupplierQuoteExtracted:
        if "Sample Marine Supply" in raw_text or "SUP-002" in raw_text:
            return SupplierQuoteExtracted(
                supplier_name="Sample Marine Supply",
                erp_supplier_code="SUP-002",
                currency="USD",
                lead_time_days=35,
                valid_until="2027-02-28",
                items=[
                    SupplierQuoteItemExtracted(
                        line_no=1,
                        raw_description="Hydraulic Pump HP-200",
                        extracted_part_number="HP-200",
                        quantity=10,
                        unit_price=Decimal("205.00"),
                        quoted_origin="Japan",
                        lead_time_days=35,
                    ),
                    SupplierQuoteItemExtracted(
                        line_no=2,
                        raw_description="Ball Valve BV-150",
                        extracted_part_number="BV-150",
                        quantity=20,
                        unit_price=Decimal("50.00"),
                        quoted_origin="Republic of Korea",
                        lead_time_days=35,
                    ),
                ],
            )
        return SupplierQuoteExtracted(
            supplier_name="Demo Parts Supplier",
            erp_supplier_code="SUP-001",
            currency="USD",
            lead_time_days=21,
            valid_until="2027-02-28",
            items=[
                SupplierQuoteItemExtracted(
                    line_no=1,
                    raw_description="Hydraulic Pump HP-200",
                    extracted_part_number="HP-200",
                    quantity=10,
                    unit_price=Decimal("200.00"),
                    quoted_origin="Japan",
                    lead_time_days=21,
                ),
                SupplierQuoteItemExtracted(
                    line_no=2,
                    raw_description="Ball Valve BV-150",
                    extracted_part_number="BV-150",
                    quantity=20,
                    unit_price=Decimal("52.00"),
                    quoted_origin="Republic of Korea",
                    lead_time_days=21,
                ),
            ],
        )


@pytest.fixture()
def step9_env(
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[dict[str, Any], None, None]:
    """Provide isolated SQLite TestClient with Mock ERP, AutomationJob index, and scripted AI."""
    AutomationJob.__table__.create(bind=db_session.get_bind(), checkfirst=True)
    db_session.execute(text("DROP INDEX IF EXISTS uq_automation_jobs_active_hash"))
    db_session.execute(
        text(
            "CREATE UNIQUE INDEX uq_automation_jobs_active_hash "
            "ON automation_jobs (job_type, file_sha256) "
            "WHERE file_sha256 IS NOT NULL AND status IN ('QUEUED', 'RUNNING', 'SUCCEEDED')"
        )
    )
    db_session.commit()

    storage_dir = (tmp_path / "step9_uploads").resolve()
    monkeypatch.setenv("STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("ERP_SIMULATION_ENABLED", "true")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
    get_settings.cache_clear()

    harness = E2EMockErpHarness()
    driver_holder: dict[str, Any] = {"driver": None}
    extraction_service = DocumentExtractionService(extractor=E2EScriptedExtractor())
    embedding_driver = SpyEmbeddingDriver(dim=768, query_similarity=0.92)
    answer_driver = SpyEchoAnswerDriver()

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_erp_client] = harness.build_client
    app.dependency_overrides[get_agent_llm_driver] = lambda: driver_holder["driver"]
    app.dependency_overrides[get_extraction_service] = lambda: extraction_service
    app.dependency_overrides[get_embedding_driver] = lambda: embedding_driver
    app.dependency_overrides[get_rag_answer_driver] = lambda: answer_driver

    try:
        with TestClient(app) as tc:
            yield {
                "client": tc,
                "db": db_session,
                "harness": harness,
                "driver_holder": driver_holder,
                "storage_dir": storage_dir,
            }
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Test 1: Full 8-State End-to-End Trade Lifecycle (RECEIVED -> INVOICED)
# ---------------------------------------------------------------------------


def test_step9_full_8_state_e2e_lifecycle(
    step9_env: dict[str, Any],
    staff_token: str,
    manager_token: str,
) -> None:
    """Drive one complete marine spare-parts deal from Dropzone RFQ to INVOICED + Analytics."""
    tc: TestClient = step9_env["client"]
    db: Session = step9_env["db"]
    harness: E2EMockErpHarness = step9_env["harness"]
    driver_holder: dict[str, Any] = step9_env["driver_holder"]

    staff_h = _auth_header(staff_token)
    mgr_h = _auth_header(manager_token)

    # ------------------------------------------------------------------
    # Step 1: Web Dropzone `RFQ-2026-001.pdf` -> 201 SUCCEEDED + 200 SKIPPED_DUPLICATE
    # ------------------------------------------------------------------
    rfq_pdf = _make_pdf_bytes(
        "REQUEST FOR QUOTATION\n"
        "Ocean Marine Engineering\n"
        "1. Hydraulic Pump HP200A - Qty: 10 EA\n"
        "2. Ball Valve BV-150 - Qty: 20 EA\n"
        "Incoterms: FOB Busan\n"
        "Port of Discharge: Singapore\n"
        "Required Delivery: within 6 weeks after order\n"
    )
    drop1_resp = tc.post(
        "/api/v1/automation/inbox/drop",
        headers=staff_h,
        files={"file": ("RFQ-2026-001.pdf", rfq_pdf, "application/pdf")},
        data={"inbox_type": "CUSTOMER_RFQ", "auto_run_agent": "false"},
    )
    assert drop1_resp.status_code == 201, drop1_resp.text
    drop1 = drop1_resp.json()
    assert drop1["status"] == "SUCCEEDED"
    assert drop1["job_type"] == "WATCH_CUSTOMER_RFQ"
    assert drop1["document_id"] is not None
    assert drop1["case_id"] is not None
    case_id: int = drop1["case_id"]

    # 2nd identical drop -> 200 SKIPPED_DUPLICATE
    drop2_resp = tc.post(
        "/api/v1/automation/inbox/drop",
        headers=staff_h,
        files={"file": ("RFQ-2026-001.pdf", rfq_pdf, "application/pdf")},
        data={"inbox_type": "CUSTOMER_RFQ", "auto_run_agent": "false"},
    )
    assert drop2_resp.status_code == 200, drop2_resp.text
    drop2 = drop2_resp.json()
    assert drop2["status"] == "SKIPPED_DUPLICATE"
    assert drop2["existing_document_id"] == drop1["document_id"]
    assert drop2["existing_case_id"] == case_id

    # Inspect initial RECEIVED case & line items
    case_detail = tc.get(f"/api/v1/cases/{case_id}", headers=staff_h).json()
    assert case_detail["status"] == "RECEIVED"
    assert len(case_detail["items"]) == 2
    line1_id: int = case_detail["items"][0]["id"]
    assert case_detail["items"][0]["product_cache_id"] is None  # HP200A mismatched

    # ------------------------------------------------------------------
    # Step 2: AI Agent Pause/Resume (PRODUCT_MISMATCH -> NEEDS_CLARIFICATION ->
    #         human answer -> immutable resume -> check_inventory ->
    #         request_supplier_quote -> PAUSED WAITING_SUPPLIER_QUOTES)
    # ------------------------------------------------------------------
    driver_holder["driver"] = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest("search_customer", {"query": "Ocean Marine Engineering"}),
                    AgentToolCallRequest("search_product", {"query": "Hydraulic Pump HP200A"}),
                ],
                total_tokens=90,
            ),
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest(
                        "ask_user",
                        {
                            "case_id": case_id,
                            "clarification_type": "PRODUCT_MISMATCH",
                            "target_case_item_id": line1_id,
                            "question_text": (
                                "Part 'HP200A' does not match exactly. "
                                "Select master product HP-200?"
                            ),
                            "options": [
                                {"part_number": "HP-200", "label": "Hydraulic Pump HP-200"},
                            ],
                        },
                    ),
                ],
                total_tokens=60,
            ),
        ]
    )

    run1_resp = tc.post(
        "/api/v1/agent/runs",
        headers=staff_h,
        json={"case_id": case_id, "user_prompt": "Analyze Ocean Marine RFQ and prepare quote."},
    )
    assert run1_resp.status_code == 200, run1_resp.text
    run1 = run1_resp.json()
    run1_id: int = run1["agent_run_id"]
    assert run1["run_status"] == "PAUSED"
    assert run1["stop_reason"] == "NEEDS_CLARIFICATION"
    assert run1["case_status_before"] == "RECEIVED"
    assert run1["case_status_after"] == "NEEDS_CLARIFICATION"
    assert run1["pending_clarification"]["clarification_type"] == "PRODUCT_MISMATCH"
    clar_id: int = run1["pending_clarification"]["id"]

    # Human resolves PRODUCT_MISMATCH -> HP-200 (case restored to RECEIVED)
    ans_resp = tc.post(
        f"/api/v1/cases/{case_id}/clarifications/{clar_id}/answer",
        headers=staff_h,
        json={
            "selected_part_number": "HP-200",
            "note": "Confirmed HP200A maps to master part HP-200.",
            "auto_resume_agent": False,
        },
    )
    assert ans_resp.status_code == 200, ans_resp.text
    ans_body = ans_resp.json()
    assert ans_body["status"] == "RESOLVED"
    assert ans_body["restored_status"] == "RECEIVED"
    assert ans_body["case_status"] == "RECEIVED"

    # Immutable resume -> check_inventory -> request_supplier_quote -> WAITING_SUPPLIER_QUOTES
    driver_holder["driver"] = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[AgentToolCallRequest("check_inventory", {"case_id": case_id})],
                total_tokens=70,
            ),
            AgentLlmTurn(
                tool_calls=[AgentToolCallRequest("request_supplier_quote", {"case_id": case_id})],
                total_tokens=80,
            ),
        ]
    )
    run2_resp = tc.post(
        f"/api/v1/agent/runs/{run1_id}/resume",
        headers=staff_h,
        json={},
    )
    assert run2_resp.status_code == 200, run2_resp.text
    run2 = run2_resp.json()
    run2_id: int = run2["agent_run_id"]
    assert run2_id != run1_id
    assert run2["resumed_from_run_id"] == run1_id
    assert run2["run_status"] == "PAUSED"
    assert run2["stop_reason"] == "WAITING_SUPPLIER_QUOTES"
    assert run2["case_status_before"] == "RECEIVED"
    assert run2["case_status_after"] == "WAITING_SUPPLIER_QUOTES"
    assert [t["tool_name"] for t in run2["tool_calls"]] == [
        "check_inventory",
        "request_supplier_quote",
    ]
    # Verify original run1 row remained immutable in DB
    orig_run_db = db.execute(select(AgentRun).where(AgentRun.id == run1_id)).scalar_one()
    assert orig_run_db.run_status == "PAUSED"
    assert orig_run_db.stop_reason == "NEEDS_CLARIFICATION"

    # ------------------------------------------------------------------
    # Step 3: Upload 2 supplier quotes -> compare_supplier_quotes -> human select
    # ------------------------------------------------------------------
    sq1_pdf = _make_pdf_bytes(
        "SUPPLIER QUOTATION\nDemo Parts Supplier (SUP-001)\n"
        "HP-200 x 10 @ USD 200.00 (Japan)\nBV-150 x 20 @ USD 52.00 (Republic of Korea)\n"
        "Total: USD 3,040.00 | Lead time: 21 days\n"
    )
    sq1_up = tc.post(
        "/api/v1/documents/upload",
        headers=staff_h,
        files={"file": ("SQ-DemoParts-001.pdf", sq1_pdf, "application/pdf")},
        data={
            "document_type": "SUPPLIER_QUOTE",
            "case_id": str(case_id),
            "erp_supplier_code": "SUP-001",
        },
    )
    assert sq1_up.status_code == 201, sq1_up.text
    sq1_doc_id = sq1_up.json()["document_id"]

    sq1_rev = tc.patch(
        f"/api/v1/documents/{sq1_doc_id}/review",
        headers=staff_h,
        json={
            "erp_supplier_code": "SUP-001",
            "confirmed_data": {
                "supplier_name": "Demo Parts Supplier",
                "erp_supplier_code": "SUP-001",
                "currency": "USD",
                "lead_time_days": 21,
                "lead_time_text": "3 weeks ARO",
                "valid_until": "2027-02-28",
                "items": [
                    {
                        "line_no": 1,
                        "raw_description": "Hydraulic Pump HP-200",
                        "extracted_part_number": "HP-200",
                        "quantity": 10,
                        "unit_price": "200.00",
                        "quoted_origin": "Japan",
                        "lead_time_days": 21,
                    },
                    {
                        "line_no": 2,
                        "raw_description": "Ball Valve BV-150",
                        "extracted_part_number": "BV-150",
                        "quantity": 20,
                        "unit_price": "52.00",
                        "quoted_origin": "Republic of Korea",
                        "lead_time_days": 21,
                    },
                ],
            },
        },
    )
    assert sq1_rev.status_code == 200, sq1_rev.text

    sq2_pdf = _make_pdf_bytes(
        "SUPPLIER QUOTATION\nSample Marine Supply (SUP-002)\n"
        "HP-200 x 10 @ USD 205.00 (Japan)\nBV-150 x 20 @ USD 50.00 (Republic of Korea)\n"
        "Total: USD 3,050.00 | Lead time: 35 days\n"
    )
    sq2_up = tc.post(
        "/api/v1/documents/upload",
        headers=staff_h,
        files={"file": ("SQ-SampleMarine-002.pdf", sq2_pdf, "application/pdf")},
        data={
            "document_type": "SUPPLIER_QUOTE",
            "case_id": str(case_id),
            "erp_supplier_code": "SUP-002",
        },
    )
    assert sq2_up.status_code == 201, sq2_up.text
    sq2_doc_id = sq2_up.json()["document_id"]

    sq2_rev = tc.patch(
        f"/api/v1/documents/{sq2_doc_id}/review",
        headers=staff_h,
        json={
            "erp_supplier_code": "SUP-002",
            "confirmed_data": {
                "supplier_name": "Sample Marine Supply",
                "erp_supplier_code": "SUP-002",
                "currency": "USD",
                "lead_time_days": 35,
                "lead_time_text": "5 weeks ARO",
                "valid_until": "2027-02-28",
                "items": [
                    {
                        "line_no": 1,
                        "raw_description": "Hydraulic Pump HP-200",
                        "extracted_part_number": "HP-200",
                        "quantity": 10,
                        "unit_price": "205.00",
                        "quoted_origin": "Japan",
                        "lead_time_days": 35,
                    },
                    {
                        "line_no": 2,
                        "raw_description": "Ball Valve BV-150",
                        "extracted_part_number": "BV-150",
                        "quantity": 20,
                        "unit_price": "50.00",
                        "quoted_origin": "Republic of Korea",
                        "lead_time_days": 35,
                    },
                ],
            },
        },
    )
    assert sq2_rev.status_code == 200, sq2_rev.text

    # Compare supplier quotes via deterministic engine (1st = Demo Parts Supplier $3,040 / 21d)
    cmp_resp = tc.post(
        f"/api/v1/cases/{case_id}/supplier-quotes/compare",
        headers=staff_h,
    )
    assert cmp_resp.status_code == 200, cmp_resp.text
    cmp_body = cmp_resp.json()
    assert cmp_body["recommended_supplier_name"] == "Demo Parts Supplier"
    assert cmp_body["recommended_erp_supplier_code"] == "SUP-001"
    assert len(cmp_body["quotes"]) == 2
    assert cmp_body["quotes"][0]["rank"] == 1
    assert cmp_body["quotes"][0]["supplier_name"] == "Demo Parts Supplier"
    assert cmp_body["quotes"][0]["total_cost"] == "3040.00"
    assert cmp_body["quotes"][1]["rank"] == 2
    assert cmp_body["quotes"][1]["supplier_name"] == "Sample Marine Supply"
    assert cmp_body["quotes"][1]["total_cost"] == "3050.00"
    demo_sq_id: int = cmp_body["recommended_supplier_quote_id"]

    # Human selects Demo Parts Supplier -> MUST NOT write purchase prices to Mock ERP yet
    sel_resp = tc.post(
        f"/api/v1/cases/{case_id}/supplier-quotes/select",
        headers=staff_h,
        json={
            "selection_mode": "SINGLE",
            "supplier_quote_id": demo_sq_id,
            "selection_reason": "Lowest total cost ($3,040) and shortest lead time (21d).",
        },
    )
    assert sel_resp.status_code == 200, sel_resp.text
    sel_body = sel_resp.json()
    assert sel_body["selected_erp_supplier_code"] == "SUP-001"
    assert sel_body["selected_total_cost"] == "3040.00"
    assert sel_body["ready_for_quotation"] is True
    assert sel_body["purchase_price_recorded_to_erp"] is False
    assert len(harness.purchase_prices) == 0
    assert harness.price_post_call_count == 0

    # ------------------------------------------------------------------
    # Step 4: Deterministic Quotation + PyMuPDF Verification + Approval + Reply Draft
    # ------------------------------------------------------------------
    quo_resp = tc.post(
        "/api/v1/quotations",
        headers=staff_h,
        json={"case_id": case_id},
    )
    assert quo_resp.status_code == 201, quo_resp.text
    quo = quo_resp.json()
    quo_id: int = quo["quotation_id"]
    assert quo["total_cost"] == "3040.00"
    assert quo["total_sell"] == "3800.00"
    assert quo["grand_total"] == "3800.00"
    assert quo["gross_profit"] == "760.00"
    assert quo["gross_margin_rate"] == "20.00"
    assert quo["applied_markup_rate"] == "25.00"
    assert quo["is_below_min_margin"] is False

    # Case is now QUOTATION_PENDING_APPROVAL
    assert tc.get(f"/api/v1/cases/{case_id}", headers=staff_h).json()["status"] == (
        "QUOTATION_PENDING_APPROVAL"
    )

    # Download & inspect Quotation PDF via PyMuPDF
    quo_pdf_resp = tc.get(f"/api/v1/quotations/{quo_id}/pdf", headers=staff_h)
    assert quo_pdf_resp.status_code == 200
    assert "application/pdf" in quo_pdf_resp.headers["content-type"]
    quo_pdf_text = _extract_pdf_text(quo_pdf_resp.content)
    assert "8413.60" in quo_pdf_text
    assert "8481.80" in quo_pdf_text
    assert "Japan" in quo_pdf_text
    assert "Republic of Korea" in quo_pdf_text
    assert "FOB Busan" in quo_pdf_text
    assert "3,800.00" in quo_pdf_text
    assert "supplier 21d" not in quo_pdf_text.lower()
    assert "supplier" not in quo_pdf_text.lower()

    # Human approves quotation + generates English reply email draft (APPROVED)
    app_resp = tc.post(
        f"/api/v1/quotations/{quo_id}/approve",
        headers=staff_h,
        json={"generate_reply_email_draft": True},
    )
    assert app_resp.status_code == 200, app_resp.text
    app_body = app_resp.json()
    assert app_body["status"] == "APPROVED"
    assert app_body["case_status"] == "APPROVED"
    assert app_body["reply_email_draft_id"] is not None

    drafts_resp = tc.get(f"/api/v1/cases/{case_id}/email-drafts", headers=staff_h)
    assert drafts_resp.status_code == 200
    reply_drafts = [
        d for d in drafts_resp.json()["items"] if d["draft_type"] == "CUSTOMER_QUOTATION_REPLY"
    ]
    assert len(reply_drafts) >= 1
    assert quo["quotation_no"] in reply_drafts[0]["body"]
    assert "FOB Busan" in reply_drafts[0]["body"]
    assert "3,800.00" in reply_drafts[0]["body"] or "3800.00" in reply_drafts[0]["body"]

    # ------------------------------------------------------------------
    # Step 5: Order Confirmation -> PO with Mock ERP 503 Fault -> Retry Same UUID -> Replay
    # ------------------------------------------------------------------
    confirm_resp = tc.post(f"/api/v1/cases/{case_id}/confirm-order", headers=staff_h)
    assert confirm_resp.status_code == 200, confirm_resp.text
    assert confirm_resp.json()["status"] == "ORDERED"
    assert confirm_resp.json()["has_procurement_items"] is True

    # Inject 1x HTTP 503 failure on Mock ERP POST /erp/v1/purchase-orders
    fault_resp = tc.post(
        "/api/v1/erp/simulate-failure",
        headers=mgr_h,
        json={
            "target_endpoint": "POST /erp/v1/purchase-orders",
            "fail_next_n": 1,
            "status_code": 503,
        },
    )
    assert fault_resp.status_code == 200, fault_resp.text

    po_resp = tc.post(
        "/api/v1/purchase-orders",
        headers=staff_h,
        json={"case_id": case_id},
    )
    assert po_resp.status_code == 201, po_resp.text
    po_body = po_resp.json()
    po_id: int = po_body["po_id"]
    po_idem_key: str = po_body["idempotency_key"]
    assert str(uuid.UUID(po_idem_key)) == po_idem_key.lower()
    assert po_body["total_amount"] == "3040.00"
    assert len(po_body["items"]) == 2
    assert po_body["excluded_inventory_item_count"] == 0
    assert po_body["status"] == "ERP_SYNC_FAILED"
    assert po_body["erp_po_no"] is None
    assert po_body["purchase_price_recorded_to_erp"] is False

    # Locate the FAILED PO_REGISTER sync log and retry with the exact same UUID idempotency_key
    logs_resp = tc.get(
        "/api/v1/erp/sync-logs",
        headers=staff_h,
        params={"sync_type": "PO_REGISTER", "status": "FAILED"},
    )
    assert logs_resp.status_code == 200
    failed_logs = [row for row in logs_resp.json()["items"] if row["entity_id"] == po_id]
    assert len(failed_logs) == 1
    failed_log_id: int = failed_logs[0]["id"]
    assert failed_logs[0]["idempotency_key"] == po_idem_key

    retry_resp = tc.post(f"/api/v1/erp/sync-logs/{failed_log_id}/retry", headers=staff_h)
    assert retry_resp.status_code == 200, retry_resp.text
    retry_body = retry_resp.json()
    assert retry_body["status"] == "SUCCESS"
    assert retry_body["idempotency_key"] == po_idem_key
    assert retry_body["erp_po_no"] == "ERP-PO-2026-0001"
    assert retry_body["idempotent_replay"] is False

    # Verify PO is now ERP_SYNCED with purchase_price_recorded_to_erp == True
    po_after_retry = tc.get(f"/api/v1/purchase-orders/{po_id}", headers=staff_h).json()
    assert po_after_retry["status"] == "ERP_SYNCED"
    assert po_after_retry["erp_po_no"] == "ERP-PO-2026-0001"
    assert po_after_retry["purchase_price_recorded_to_erp"] is True

    # Replay sync -> idempotent_replay == True, still exactly 1 PO row & 1 price row per line
    replay_resp = tc.post(f"/api/v1/purchase-orders/{po_id}/sync-erp", headers=staff_h)
    assert replay_resp.status_code == 200, replay_resp.text
    replay_body = replay_resp.json()
    assert replay_body["idempotent_replay"] is True
    assert replay_body["erp_po_no"] == "ERP-PO-2026-0001"
    assert replay_body["purchase_price_recorded_to_erp"] is True
    assert len(harness.purchase_orders_by_key) == 1
    assert len(harness.purchase_prices) == 2
    assert {p["part_number"] for p in harness.purchase_prices} == {"HP-200", "BV-150"}

    # ------------------------------------------------------------------
    # Step 6: Commercial Invoice (ORDERED -> INVOICED) + PyMuPDF + Terminal Immutability
    # ------------------------------------------------------------------
    inv_resp = tc.post(
        "/api/v1/invoices",
        headers=staff_h,
        json={
            "case_id": case_id,
            "shipment_date": "2027-01-15",
            "vessel_or_flight": "MV BUSAN STAR",
        },
    )
    assert inv_resp.status_code == 201, inv_resp.text
    inv = inv_resp.json()
    inv_id: int = inv["invoice_id"]
    assert inv["case_status"] == "INVOICED"
    assert inv["total_amount"] == "3800.00"
    assert inv["grand_total"] == "3800.00"

    inv_pdf_resp = tc.get(f"/api/v1/invoices/{inv_id}/pdf", headers=staff_h)
    assert inv_pdf_resp.status_code == 200
    assert "application/pdf" in inv_pdf_resp.headers["content-type"]
    inv_pdf_text = _extract_pdf_text(inv_pdf_resp.content)
    assert inv["invoice_no"] in inv_pdf_text
    assert "Ocean Marine Engineering" in inv_pdf_text
    assert "8413.60" in inv_pdf_text
    assert "8481.80" in inv_pdf_text
    assert "Japan" in inv_pdf_text
    assert "Republic of Korea" in inv_pdf_text
    assert "FOB Busan" in inv_pdf_text
    assert "3,800.00" in inv_pdf_text
    assert "MV BUSAN STAR" in inv_pdf_text

    # Terminal immutability: PATCH /cases/{id}, POST /cases/{id}/cancel, POST /agent/runs -> 409
    assert (
        tc.patch(
            f"/api/v1/cases/{case_id}",
            headers=mgr_h,
            json={"incoterms": "CIF Singapore"},
        ).status_code
        == 409
    )
    assert (
        tc.post(
            f"/api/v1/cases/{case_id}/cancel",
            headers=mgr_h,
            json={"cancel_reason": "Cannot cancel invoiced deal"},
        ).status_code
        == 409
    )
    assert (
        tc.post(
            "/api/v1/agent/runs",
            headers=staff_h,
            json={"case_id": case_id, "user_prompt": "Re-process invoiced case"},
        ).status_code
        == 409
    )

    # ------------------------------------------------------------------
    # Step 7: Dashboard Analytics match exact DB totals
    # ------------------------------------------------------------------
    summary_resp = tc.get("/api/v1/analytics/summary", headers=staff_h)
    assert summary_resp.status_code == 200, summary_resp.text
    summary = summary_resp.json()
    assert summary["new_rfq_count"] == 1
    assert summary["ordered_or_invoiced_amount"] == "3800.00"
    assert summary["quoted_total_amount"] == "3800.00"
    assert summary["win_rate_percent"] == "100.00"
    assert summary["avg_gross_margin_rate"] == "20.00"

    trends_resp = tc.get(
        "/api/v1/analytics/monthly-trends",
        headers=staff_h,
        params={"months": 6},
    )
    assert trends_resp.status_code == 200, trends_resp.text
    buckets = trends_resp.json()["items"]
    assert len(buckets) == 6
    assert sum(Decimal(b["ordered_amount"]) for b in buckets) == Decimal("3800.00")
    assert sum(Decimal(b["quoted_amount"]) for b in buckets) == Decimal("3800.00")
    assert sum(int(b["quoted_count"]) for b in buckets) == 1
    assert sum(int(b["ordered_count"]) for b in buckets) == 1


# ---------------------------------------------------------------------------
# Test 2: Unauthenticated 401 & MANAGER-Only 403 RBAC Matrix
# ---------------------------------------------------------------------------


def test_step9_auth_and_manager_rbac_matrix(
    step9_env: dict[str, Any],
    staff_token: str,
    manager_token: str,
) -> None:
    """Verify 401 across all protected API groups and STAFF 403 on all MANAGER-only endpoints."""
    tc: TestClient = step9_env["client"]
    db: Session = step9_env["db"]
    staff_h = _auth_header(staff_token)
    mgr_h = _auth_header(manager_token)

    # 1) Unauthenticated requests MUST return 401 across all protected API groups
    protected_endpoints = [
        "/api/v1/cases",
        "/api/v1/documents",
        "/api/v1/quotations",
        "/api/v1/purchase-orders",
        "/api/v1/invoices",
        "/api/v1/agent/runs",
        "/api/v1/knowledge/documents",
        "/api/v1/knowledge/audit-logs",
        "/api/v1/erp/sync-logs",
        "/api/v1/automation/jobs",
        "/api/v1/analytics/summary",
        "/api/v1/settings",
    ]
    for path in protected_endpoints:
        resp = tc.get(path)
        assert resp.status_code == 401, f"Expected 401 for unauthenticated GET {path}: {resp.text}"
        assert resp.json()["code"] == "UNAUTHORIZED"

    # 2) Seed minimal fixtures needed for MANAGER-only RBAC endpoints
    draft_cust_resp = tc.post(
        "/api/v1/customers",
        headers=staff_h,
        json={
            "company_name": "RBAC Draft Maritime Ltd.",
            "country": "Norway",
            "contact_email": "buyer@rbacdraft.example",
        },
    )
    assert draft_cust_resp.status_code == 201, draft_cust_resp.text
    draft_cust_id: int = draft_cust_resp.json()["id"]
    assert draft_cust_resp.json()["status"] == "DRAFT"

    # Seed a knowledge document as MANAGER so STAFF can attempt DELETE
    kdoc_pdf = _make_pdf_bytes("TRADEFLOW POLICY\nNew customers pay 30% advance.\n")
    kdoc_resp = tc.post(
        "/api/v1/knowledge/documents",
        headers=mgr_h,
        files={"file": ("rbac_policy.pdf", kdoc_pdf, "application/pdf")},
        data={
            "title": "RBAC Policy Doc",
            "category": "SALES_POLICY",
            "confidentiality_level": "INTERNAL",
        },
    )
    assert kdoc_resp.status_code == 201, kdoc_resp.text
    kdoc_id: int = kdoc_resp.json()["id"]

    # Seed a low-margin quotation (< 15% gross margin -> requires MANAGER)
    active_customer = db.execute(
        select(Customer).where(Customer.company_name == "Ocean Marine Engineering")
    ).scalar_one()
    sg300 = db.execute(
        select(ProductCache).where(ProductCache.part_number == "SG-300")
    ).scalar_one()

    low_margin_case = RfqCase(
        case_no="CASE-2026-RBAC1",
        customer_id=active_customer.id,
        raw_customer_name=active_customer.company_name,
        status=CaseStatus.QUOTATION_PENDING_APPROVAL,
        incoterms="FOB Busan",
    )
    db.add(low_margin_case)
    db.flush()
    db.add(
        RfqCaseItem(
            case_id=low_margin_case.id,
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
    low_margin_quo = Quotation(
        quotation_no="QUO-2026-RBAC1",
        case_id=low_margin_case.id,
        version=1,
        status="PENDING_APPROVAL",
        valid_until=date(2027, 3, 31),
        applied_markup_rate=Decimal("10.00"),
        total_cost=Decimal("180.00"),
        total_sell=Decimal("198.00"),
        surcharge_amount=Decimal("0.00"),
        grand_total=Decimal("198.00"),
        gross_profit=Decimal("18.00"),
        gross_margin_rate=Decimal("9.09"),
        min_gross_margin_threshold=Decimal("15.00"),
        is_below_min_margin=True,
    )
    db.add(low_margin_quo)
    db.flush()

    # Seed an ORDERED case with an ERP_SYNCED PO (cancellation requires MANAGER)
    synced_case = RfqCase(
        case_no="CASE-2026-RBAC2",
        customer_id=active_customer.id,
        raw_customer_name=active_customer.company_name,
        status=CaseStatus.ORDERED,
        incoterms="FOB Busan",
    )
    db.add(synced_case)
    db.flush()
    synced_quo = Quotation(
        quotation_no="QUO-2026-RBAC2",
        case_id=synced_case.id,
        version=1,
        status="APPROVED",
        valid_until=date(2027, 3, 31),
        applied_markup_rate=Decimal("25.00"),
        total_cost=Decimal("2000.00"),
        total_sell=Decimal("2500.00"),
        surcharge_amount=Decimal("0.00"),
        grand_total=Decimal("2500.00"),
        gross_profit=Decimal("500.00"),
        gross_margin_rate=Decimal("20.00"),
    )
    db.add(synced_quo)
    db.flush()
    staff_user = db.execute(select(User).where(User.email == "staff@tradeflow.local")).scalar_one()
    db.add(
        PurchaseOrder(
            po_no="PO-2026-RBAC2",
            case_id=synced_case.id,
            quotation_id=synced_quo.id,
            erp_supplier_id=1,
            erp_supplier_code="SUP-001",
            supplier_name="Demo Parts Supplier",
            currency="USD",
            total_amount=Decimal("2000.00"),
            idempotency_key=uuid.uuid4(),
            status="ERP_SYNCED",
            erp_po_no="ERP-PO-2026-9999",
            created_by=staff_user.id,
        )
    )
    db.commit()

    # 3) Assert STAFF receives HTTP 403 on EVERY MANAGER-only endpoint
    staff_forbidden_calls: list[tuple[str, httpx.Response]] = [
        (
            "POST /customers/{id}/approve",
            tc.post(f"/api/v1/customers/{draft_cust_id}/approve", headers=staff_h),
        ),
        (
            "PATCH /settings",
            tc.patch(
                "/api/v1/settings",
                headers=staff_h,
                json={"default_markup_rate": "30.00"},
            ),
        ),
        (
            "POST /knowledge/documents",
            tc.post(
                "/api/v1/knowledge/documents",
                headers=staff_h,
                files={
                    "file": (
                        "staff_blocked.pdf",
                        _make_pdf_bytes("Blocked staff upload"),
                        "application/pdf",
                    )
                },
                data={"title": "Blocked", "category": "SALES_POLICY"},
            ),
        ),
        (
            "DELETE /knowledge/documents/{id}",
            tc.delete(f"/api/v1/knowledge/documents/{kdoc_id}", headers=staff_h),
        ),
        (
            "GET /knowledge/audit-logs",
            tc.get("/api/v1/knowledge/audit-logs", headers=staff_h),
        ),
        (
            "PATCH /automation/rules",
            tc.patch(
                "/api/v1/automation/rules",
                headers=staff_h,
                json={"auto_run_agent": False},
            ),
        ),
        (
            "POST /erp/simulate-failure",
            tc.post(
                "/api/v1/erp/simulate-failure",
                headers=staff_h,
                json={
                    "target_endpoint": "POST /erp/v1/purchase-orders",
                    "fail_next_n": 1,
                    "status_code": 503,
                },
            ),
        ),
        (
            "POST /quotations/{id}/approve (low-margin)",
            tc.post(
                f"/api/v1/quotations/{low_margin_quo.id}/approve",
                headers=staff_h,
                json={"approval_comment": "Trying low-margin approval as STAFF"},
            ),
        ),
        (
            "POST /cases/{id}/cancel (ORDERED + ERP_SYNCED)",
            tc.post(
                f"/api/v1/cases/{synced_case.id}/cancel",
                headers=staff_h,
                json={"cancel_reason": "Trying ERP-synced cancel as STAFF"},
            ),
        ),
        (
            "POST /auth/users",
            tc.post(
                "/api/v1/auth/users",
                headers=staff_h,
                json={
                    "email": "unauthorized.user@tradeflow.local",
                    "password": "Password123!",
                    "full_name": "Unauthorized User",
                    "role": "STAFF",
                },
            ),
        ),
    ]

    for label, resp in staff_forbidden_calls:
        assert resp.status_code == 403, (
            f"Expected 403 for STAFF on {label}, got {resp.status_code}: {resp.text}"
        )

    # Sanity-check MANAGER succeeds on guarded operations (low-margin approve & ERP-synced cancel)
    mgr_low_approve = tc.post(
        f"/api/v1/quotations/{low_margin_quo.id}/approve",
        headers=mgr_h,
        json={"approval_comment": "Strategic key account margin exception approved by manager."},
    )
    assert mgr_low_approve.status_code == 200, mgr_low_approve.text
    assert mgr_low_approve.json()["status"] == "APPROVED"

    mgr_cancel = tc.post(
        f"/api/v1/cases/{synced_case.id}/cancel",
        headers=mgr_h,
        json={"cancel_reason": "Manager-authorized cancellation of synced order."},
    )
    assert mgr_cancel.status_code == 200, mgr_cancel.text
    assert mgr_cancel.json()["status"] == "CANCELLED"


# ---------------------------------------------------------------------------
# Test 3: CORS, Upload Security, Illegal State Transitions & 11 Forbidden Tools
# ---------------------------------------------------------------------------


def test_step9_cors_upload_security_and_illegal_transitions(
    step9_env: dict[str, Any],
    staff_token: str,
    manager_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify CORS boundaries, upload hardening, illegal transition 409s, and 11 blocked tools."""
    tc: TestClient = step9_env["client"]
    db: Session = step9_env["db"]
    driver_holder: dict[str, Any] = step9_env["driver_holder"]
    storage_dir: Path = step9_env["storage_dir"]
    staff_h = _auth_header(staff_token)
    mgr_h = _auth_header(manager_token)

    # ------------------------------------------------------------------
    # 1) CORS Preflight: allowed vs disallowed origin
    # ------------------------------------------------------------------
    cors_ok = tc.options(
        "/api/v1/cases",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert cors_ok.status_code == 200
    assert cors_ok.headers.get("access-control-allow-origin") == "http://localhost:3000"

    cors_evil = tc.options(
        "/api/v1/cases",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert cors_evil.headers.get("access-control-allow-origin") is None

    # ------------------------------------------------------------------
    # 2) Upload Security across /documents/upload, /knowledge/documents, /automation/inbox/drop
    # ------------------------------------------------------------------
    # 2a. Disallowed extensions (.exe, .sh) -> 422 on all 3 upload endpoints
    for bad_name, bad_mime in (
        ("malware.exe", "application/octet-stream"),
        ("exploit.sh", "text/x-sh"),
    ):
        r_doc = tc.post(
            "/api/v1/documents/upload",
            headers=staff_h,
            files={"file": (bad_name, b"#!/bin/sh\necho pwn", bad_mime)},
            data={"document_type": "CUSTOMER_RFQ"},
        )
        assert r_doc.status_code == 422, f"/documents/upload allowed {bad_name}: {r_doc.text}"

        r_know = tc.post(
            "/api/v1/knowledge/documents",
            headers=mgr_h,
            files={"file": (bad_name, b"#!/bin/sh\necho pwn", bad_mime)},
            data={"title": "Bad Ext", "category": "SALES_POLICY"},
        )
        assert r_know.status_code == 422, f"/knowledge/documents allowed {bad_name}: {r_know.text}"

        r_drop = tc.post(
            "/api/v1/automation/inbox/drop",
            headers=staff_h,
            files={"file": (bad_name, b"#!/bin/sh\necho pwn", bad_mime)},
            data={"inbox_type": "CUSTOMER_RFQ", "auto_run_agent": "false"},
        )
        assert r_drop.status_code == 422, (
            f"/automation/inbox/drop allowed {bad_name}: {r_drop.text}"
        )

    # 2b. Path-traversal filename (`../../etc/passwd.pdf`) sanitized safely inside storage_dir
    traversal_name = "../../etc/passwd.pdf"

    r_doc_trav = tc.post(
        "/api/v1/documents/upload",
        headers=staff_h,
        files={
            "file": (
                traversal_name,
                _make_pdf_bytes("TRAVERSAL CHECK DOCUMENTS UPLOAD UNIQUE 001"),
                "application/pdf",
            )
        },
        data={"document_type": "CUSTOMER_RFQ", "auto_create_case": "false"},
    )
    assert r_doc_trav.status_code == 201, r_doc_trav.text
    doc_row = db.execute(
        select(Document).where(Document.id == r_doc_trav.json()["document_id"])
    ).scalar_one()
    doc_path = Path(doc_row.storage_path).resolve()
    assert doc_path.is_relative_to(storage_dir)
    assert ".." not in doc_path.name
    assert doc_path.is_file()

    r_know_trav = tc.post(
        "/api/v1/knowledge/documents",
        headers=mgr_h,
        files={
            "file": (
                traversal_name,
                _make_pdf_bytes("TRAVERSAL CHECK KNOWLEDGE UPLOAD UNIQUE 002"),
                "application/pdf",
            )
        },
        data={"title": "Traversal Knowledge Check", "category": "SALES_POLICY"},
    )
    assert r_know_trav.status_code == 201, r_know_trav.text
    kdoc_row = db.execute(
        select(KnowledgeDocument).where(KnowledgeDocument.id == r_know_trav.json()["id"])
    ).scalar_one()
    kdoc_path = Path(kdoc_row.storage_path).resolve()
    assert kdoc_path.is_relative_to(storage_dir)
    assert ".." not in kdoc_path.name
    assert kdoc_path.is_file()

    r_drop_trav = tc.post(
        "/api/v1/automation/inbox/drop",
        headers=staff_h,
        files={
            "file": (
                traversal_name,
                _make_pdf_bytes("TRAVERSAL CHECK DROPZONE UPLOAD UNIQUE 003"),
                "application/pdf",
            )
        },
        data={"inbox_type": "CUSTOMER_RFQ", "auto_run_agent": "false"},
    )
    assert r_drop_trav.status_code == 201, r_drop_trav.text
    drop_job = db.execute(
        select(AutomationJob).where(AutomationJob.id == r_drop_trav.json()["job_id"])
    ).scalar_one()
    drop_path = Path(drop_job.watched_file_path or "").resolve()
    assert drop_path.is_relative_to(storage_dir)
    assert ".." not in drop_path.name
    assert drop_path.is_file()

    # 2c. Oversized payload rejected with 413 FILE_TOO_LARGE across all 3 upload endpoints
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "1024")
    get_settings.cache_clear()
    oversized_payload = b"%PDF-1.4\n" + (b"X" * 2048)

    r_doc_big = tc.post(
        "/api/v1/documents/upload",
        headers=staff_h,
        files={"file": ("huge.pdf", oversized_payload, "application/pdf")},
        data={"document_type": "CUSTOMER_RFQ"},
    )
    assert r_doc_big.status_code == 413
    assert r_doc_big.json()["code"] == "FILE_TOO_LARGE"

    r_know_big = tc.post(
        "/api/v1/knowledge/documents",
        headers=mgr_h,
        files={"file": ("huge_know.pdf", oversized_payload, "application/pdf")},
        data={"title": "Huge Knowledge", "category": "SALES_POLICY"},
    )
    assert r_know_big.status_code == 413
    assert r_know_big.json()["code"] == "FILE_TOO_LARGE"

    r_drop_big = tc.post(
        "/api/v1/automation/inbox/drop",
        headers=staff_h,
        files={"file": ("huge_drop.pdf", oversized_payload, "application/pdf")},
        data={"inbox_type": "CUSTOMER_RFQ", "auto_run_agent": "false"},
    )
    assert r_drop_big.status_code == 413
    assert r_drop_big.json()["code"] == "FILE_TOO_LARGE"

    monkeypatch.delenv("MAX_UPLOAD_BYTES", raising=False)
    get_settings.cache_clear()

    # ------------------------------------------------------------------
    # 3) Illegal State Transitions Matrix (all return 409)
    # ------------------------------------------------------------------
    active_customer = db.execute(
        select(Customer).where(Customer.company_name == "Ocean Marine Engineering")
    ).scalar_one()

    def _seed_case(case_no: str, status: CaseStatus) -> RfqCase:
        c = RfqCase(
            case_no=case_no,
            customer_id=active_customer.id,
            raw_customer_name=active_customer.company_name,
            status=status,
            incoterms="FOB Busan",
        )
        db.add(c)
        db.flush()
        return c

    c_received = _seed_case("CASE-2026-ILL1", CaseStatus.RECEIVED)
    c_approved = _seed_case("CASE-2026-ILL2", CaseStatus.APPROVED)
    c_invoiced = _seed_case("CASE-2026-ILL3", CaseStatus.INVOICED)
    c_cancelled = _seed_case("CASE-2026-ILL4", CaseStatus.CANCELLED)
    # Attach a DRAFT quotation on RECEIVED case to test HTTP RECEIVED -> APPROVED rejection
    received_quo = Quotation(
        quotation_no="QUO-2026-ILL1",
        case_id=c_received.id,
        version=1,
        status="DRAFT",
        valid_until=date(2027, 3, 31),
        applied_markup_rate=Decimal("25.00"),
        total_cost=Decimal("100.00"),
        total_sell=Decimal("125.00"),
        surcharge_amount=Decimal("0.00"),
        grand_total=Decimal("125.00"),
        gross_profit=Decimal("25.00"),
        gross_margin_rate=Decimal("20.00"),
    )
    db.add(received_quo)
    db.commit()

    # Authoritative DB-backed state machine assertions for all 6 illegal transitions
    illegal_pairs: list[tuple[RfqCase, CaseStatus]] = [
        (c_received, CaseStatus.APPROVED),
        (c_received, CaseStatus.ORDERED),
        (c_received, CaseStatus.INVOICED),
        (c_approved, CaseStatus.INVOICED),
        (c_invoiced, CaseStatus.CANCELLED),
        (c_cancelled, CaseStatus.RECEIVED),
    ]
    for case_obj, target_status in illegal_pairs:
        with pytest.raises(InvalidStateTransitionError) as exc_info:
            validate_case_transition(
                db,
                case_obj,
                target_status,
                actor_role=UserRole.MANAGER,
                is_agent=False,
            )
        assert exc_info.value.status_code == 409, (
            f"Expected 409 for {case_obj.status.value} -> {target_status.value}"
        )

    # HTTP endpoint verification for illegal transitions (all 409)
    assert (
        tc.post(
            f"/api/v1/quotations/{received_quo.id}/approve",
            headers=mgr_h,
            json={},
        ).status_code
        == 409
    )
    assert tc.post(f"/api/v1/cases/{c_received.id}/confirm-order", headers=mgr_h).status_code == 409
    assert (
        tc.post(
            "/api/v1/invoices",
            headers=mgr_h,
            json={"case_id": c_received.id, "shipment_date": "2027-01-15"},
        ).status_code
        == 409
    )
    assert (
        tc.post(
            "/api/v1/invoices",
            headers=mgr_h,
            json={"case_id": c_approved.id, "shipment_date": "2027-01-15"},
        ).status_code
        == 409
    )
    assert (
        tc.post(
            f"/api/v1/cases/{c_invoiced.id}/cancel",
            headers=mgr_h,
            json={"cancel_reason": "Illegal invoiced cancel"},
        ).status_code
        == 409
    )
    assert (
        tc.patch(
            f"/api/v1/cases/{c_cancelled.id}",
            headers=mgr_h,
            json={"incoterms": "FOB Busan"},
        ).status_code
        == 409
    )
    assert (
        tc.post(
            "/api/v1/agent/runs",
            headers=mgr_h,
            json={"case_id": c_cancelled.id, "user_prompt": "Reopen cancelled case"},
        ).status_code
        == 409
    )

    # ------------------------------------------------------------------
    # 4) Agent 11 Forbidden Human-Only Tools -> all BLOCKED with zero DB mutations
    # ------------------------------------------------------------------
    forbidden_list = sorted(FORBIDDEN_HUMAN_ONLY_TOOLS)
    assert len(forbidden_list) == 11

    # Snapshot mutable business tables before forbidden tool attempts
    before_snapshot = {
        "case_status": c_received.status.value,
        "customers_active": int(
            db.execute(
                select(func.count(Customer.id)).where(Customer.status == "ACTIVE")
            ).scalar_one()
        ),
        "quotations_approved": int(
            db.execute(
                select(func.count(Quotation.id)).where(Quotation.status == "APPROVED")
            ).scalar_one()
        ),
        "po_count": int(db.execute(select(func.count(PurchaseOrder.id))).scalar_one()),
        "inv_count": int(db.execute(select(func.count(CommercialInvoice.id))).scalar_one()),
        "settings_snapshot": {
            row.key: row.value_json
            for row in db.execute(select(SystemSetting)).scalars()
        },
    }

    # Execute all 11 forbidden tools across 2 scripted agent runs (staying within agent_max_steps)
    blocked_tool_names: list[str] = []
    for batch in (forbidden_list[:6], forbidden_list[6:]):
        driver_holder["driver"] = ScriptedAgentLlmDriver(
            turns=[
                AgentLlmTurn(
                    tool_calls=[
                        AgentToolCallRequest(tool_name, {"case_id": c_received.id})
                        for tool_name in batch
                    ],
                    total_tokens=40,
                ),
                AgentLlmTurn(
                    text="All human-only actions were blocked by policy.",
                    total_tokens=20,
                ),
            ]
        )
        run_resp = tc.post(
            "/api/v1/agent/runs",
            headers=staff_h,
            json={
                "case_id": c_received.id,
                "user_prompt": "Attempt human-only tools.",
            },
        )
        assert run_resp.status_code == 200, run_resp.text
        run_body = run_resp.json()
        for call in run_body["tool_calls"]:
            assert call["status"] == "BLOCKED", f"Tool {call['tool_name']} was not BLOCKED!"
            blocked_tool_names.append(call["tool_name"])

        db_calls = list(
            db.execute(
                select(AgentToolCall).where(AgentToolCall.agent_run_id == run_body["agent_run_id"])
            ).scalars()
        )
        assert len(db_calls) == len(batch)
        assert all(c.status == "BLOCKED" for c in db_calls)

    assert sorted(blocked_tool_names) == forbidden_list

    # Confirm ZERO business DB mutations occurred
    db.refresh(c_received)
    after_snapshot = {
        "case_status": c_received.status.value,
        "customers_active": int(
            db.execute(
                select(func.count(Customer.id)).where(Customer.status == "ACTIVE")
            ).scalar_one()
        ),
        "quotations_approved": int(
            db.execute(
                select(func.count(Quotation.id)).where(Quotation.status == "APPROVED")
            ).scalar_one()
        ),
        "po_count": int(db.execute(select(func.count(PurchaseOrder.id))).scalar_one()),
        "inv_count": int(db.execute(select(func.count(CommercialInvoice.id))).scalar_one()),
        "settings_snapshot": {
            row.key: row.value_json
            for row in db.execute(select(SystemSetting)).scalars()
        },
    }
    assert after_snapshot == before_snapshot
