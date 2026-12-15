"""Comprehensive security hardening tests (S2, S3, S4, and Rec #2).

Covers:
- S2: Deterministic reversible PII masking (`PiiMasker`, false-positive protection on
  marine trade codes, `llm_pii_masking_enabled` setting toggle, and all 3 external
  Gemini call sites: extraction_service, agent_service, rag_service).
- S3: Knowledge document confidentiality levels (`PUBLIC`, `INTERNAL`, `RESTRICTED`)
  with immediate 422 `RESTRICTED_DOCUMENT_BLOCKED` rejection prior to disk/embedding.
- S4: RAG query audit logging (`rag_query_audit_logs`) for both `KNOWLEDGE_API` and
  `AGENT_TOOL` (always masking PII even when `llm_pii_masking_enabled=False`) plus
  `MANAGER`-only `GET /api/v1/knowledge/audit-logs` with filters & pagination.
- Rec #2: `CLOSEST_DOCUMENT_MIN_SIMILARITY = 0.50` floor for `closest_document_title`
  and refusal hint suppression below 0.50.
"""

from __future__ import annotations

import io
import json
import math
from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.models.cases import RfqCase
from app.models.master import Customer, User
from app.models.operations import KnowledgeDocument, RagQueryAuditLog
from app.services.agent_service import (
    AgentLlmTurn,
    AgentToolCallRequest,
    get_agent_llm_driver,
)
from app.services.erp_client import ErpClient, get_erp_client
from app.services.extraction_service import (
    DocumentExtractionService,
    GeminiStructuredExtractor,
)
from app.services.ocr_service import OcrResult
from app.services.pii_masking import (
    PiiMasker,
    is_pii_masking_enabled,
    mask_pii,
    mask_pii_in_structure,
    restore_pii,
    restore_pii_in_structure,
)
from app.services.rag_service import (
    CLOSEST_DOCUMENT_MIN_SIMILARITY,
    INSUFFICIENT_EVIDENCE_ANSWER,
    EmbeddingTaskType,
    get_embedding_driver,
    get_rag_answer_driver,
    validate_and_normalize_embedding,
)
from tests.test_step6_agent import ScriptedAgentLlmDriver
from tests.test_step7_rag import SAMPLE_KNOWLEDGE_DIR


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_text_pdf_bytes(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica", 10)
    y = 800
    for line in lines:
        c.drawString(40, y, line)
        y -= 16
    c.showPage()
    c.save()
    return buf.getvalue()


def _make_mock_erp() -> ErpClient:
    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [], "total": 0})

    return ErpClient(
        base_url="http://mock-erp.sec9:8001",
        api_key="sec9-test-key",
        timeout=2.0,
        transport=httpx.MockTransport(_handler),
    )


class SpyEmbeddingDriver:
    """Captures exact texts sent to `embed_texts` and returns controllable unit vectors."""

    def __init__(self, *, dim: int = 768, query_similarity: float = 0.92) -> None:
        self.dim = dim
        self.query_similarity = query_similarity
        self.calls: list[dict[str, Any]] = []

    def embed_texts(
        self,
        texts: list[str],
        *,
        task_type: EmbeddingTaskType,
        model_name: str,
        output_dimensionality: int,
        timeout_seconds: float,
    ) -> list[list[float]]:
        self.calls.append(
            {
                "texts": list(texts),
                "task_type": task_type,
                "model_name": model_name,
                "output_dimensionality": output_dimensionality,
            }
        )
        if task_type == "RETRIEVAL_DOCUMENT":
            # All document chunks sit on e_0 = [1, 0, ...]
            return [[1.0] + [0.0] * (self.dim - 1) for _ in texts]

        # Query vector has exact cosine similarity `self.query_similarity` with e_0
        sim = max(-1.0, min(1.0, self.query_similarity))
        ortho = math.sqrt(max(0.0, 1.0 - sim * sim))
        vec = [sim, ortho] + [0.0] * (self.dim - 2)
        return [validate_and_normalize_embedding(vec, expected_dim=self.dim) for _ in texts]


class SpyEchoAnswerDriver:
    """Captures prompts passed to `generate_answer` and echoes tokens back."""

    def __init__(self, reply_builder: Any | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reply_builder = reply_builder

    def generate_answer(
        self,
        *,
        system_instruction: str,
        prompt: str,
        model_name: str,
        timeout_seconds: float,
    ) -> str:
        self.calls.append(
            {
                "system_instruction": system_instruction,
                "prompt": prompt,
                "model_name": model_name,
            }
        )
        if self.reply_builder is not None:
            return str(self.reply_builder(prompt))
        return "근거 기반 답변: 담당자 [EMAIL_1], 연락처 [PHONE_1]로 문의하세요."


# ---------------------------------------------------------------------------
# 1. S2 Unit Tests — PiiMasker, Deterministic Tokens, & Zero Trade False Positives
# ---------------------------------------------------------------------------


def test_pii_masker_masks_emails_accounts_phones_and_restores_losslessly() -> None:
    sample = (
        "Buyer Contact: procurement@oceanmarine.example (cc: procurement@oceanmarine.example, "
        "finance@oceanmarine.example)\n"
        "Tel: +65-6000-1001 / Mobile: 010-1234-5678 / Busan Fax: 051-740-1234\n"
        "IBAN: DE89 3704 0044 0532 0130 00 USD | Alt IBAN: GB29NWBK60161331926819\n"
        "Account No.: 110-123-456789 | 계좌번호: 1002-555-678901 | NH: 301-1234-5678-91\n"
        "Repeat Tel: +65-6000-1001"
    )
    masker = PiiMasker()
    res = masker.mask_text_with_stats(sample)

    # Raw PII must NEVER appear in masked output
    for raw_pii in (
        "procurement@oceanmarine.example",
        "finance@oceanmarine.example",
        "+65-6000-1001",
        "010-1234-5678",
        "051-740-1234",
        "DE89 3704 0044 0532 0130 00",
        "GB29NWBK60161331926819",
        "110-123-456789",
        "1002-555-678901",
        "301-1234-5678-91",
    ):
        assert raw_pii not in res.masked_text

    # Repeated identical values map to the EXACT same placeholder token
    assert res.masked_text.count("[EMAIL_1]") == 2
    assert "[EMAIL_2]" in res.masked_text
    assert res.masked_text.count("[PHONE_1]") == 2
    assert "[PHONE_2]" in res.masked_text
    assert "[PHONE_3]" in res.masked_text
    assert "[ACCOUNT_1]" in res.masked_text
    assert " USD " in res.masked_text  # IBAN did not swallow trailing currency code
    assert "Account No.: " in res.masked_text
    assert "계좌번호: " in res.masked_text
    assert res.redaction_count == 12

    # Lossless restoration
    assert masker.restore_text(res.masked_text) == sample
    assert restore_pii(res.masked_text, res.token_map) == sample


def test_pii_masker_avoids_false_positives_on_trade_codes_dates_and_money() -> None:
    trade_text = (
        "RFQ No: RFQ-2026-001 | Case: CASE-2026-001 | Date: 2026-12-14\n"
        "Item 1: Hydraulic Pump HP-200 (HS Code 8413.60 / 8413.60.9000) Qty 10 EA USD 3,800.00\n"
        "Item 2: Marine Pressure Sensor MP-900 (HS 9026.20, 4-20mA, IP67) USD 1,250,000.00\n"
        "Item 3: Repair Kit HP-200A-KIT, Ball Valve BV-150 (DN150 PN16), Gasket SG-300\n"
        "Supplier: SUP-001 | Policy: TF-POL-001 | Markup 25.00% | Min Margin 15.00%"
    )
    res = mask_pii(trade_text)
    assert res.redaction_count == 0
    assert res.token_map == {}
    assert res.masked_text == trade_text


def test_pii_mask_and_restore_in_nested_structures() -> None:
    masker = PiiMasker()
    payload = {
        "customer": {
            "email": "buyer@nordic.example",
            "phone": "+47-22-1234-5678",
            "qty": 10,
            "active": True,
        },
        "notes": ["Contact buyer@nordic.example", "Account #: 110-123-456789"],
    }
    masked = mask_pii_in_structure(payload, masker)
    assert masked["customer"]["email"] == "[EMAIL_1]"
    assert masked["customer"]["phone"] == "[PHONE_1]"
    assert masked["customer"]["qty"] == 10
    assert masked["customer"]["active"] is True
    assert masked["notes"][0] == "Contact [EMAIL_1]"
    assert masked["notes"][1] == "Account #: [ACCOUNT_1]"

    restored = restore_pii_in_structure(masked, masker.token_map)
    assert restored == payload


def test_pii_masker_masks_rrn_compact_phones_and_no_plus_intl_phones() -> None:
    sample = (
        "대표자 주민등록번호: 800101-1234567 / 공동대표: 950725-2345678 / 재확인: 800101-1234567\n"
        "국내 휴대폰(붙여쓰기): 01012345678, 구번호 0119876543\n"
        "국제전화(+ 붙여쓰기): +6561234567, +821012345678, +14155550199\n"
        "국제전화(+ 생략): 82-51-000-0101, 82-10-1234-5678, 65-6123-4567, "
        "1-415-555-0199, 44-20-7946-0958, 81-3-1234-5678.\n"
        "계좌번호 유지 확인: 110-123-456789 | 1002-123-456789 | 123-45-678901 | 301-1234-5678-91"
    )
    masker = PiiMasker()
    res = masker.mask_text_with_stats(sample)

    # All 4 new PII types + bank accounts must be absent from masked output
    for raw in (
        "800101-1234567",
        "950725-2345678",
        "01012345678",
        "0119876543",
        "+6561234567",
        "+821012345678",
        "+14155550199",
        "82-51-000-0101",
        "82-10-1234-5678",
        "65-6123-4567",
        "1-415-555-0199",
        "44-20-7946-0958",
        "81-3-1234-5678",
        "110-123-456789",
        "1002-123-456789",
        "123-45-678901",
        "301-1234-5678-91",
    ):
        assert raw not in res.masked_text

    # RRNs must map to [RRN_N] (never [ACCOUNT_N]), with deterministic dedup
    assert res.masked_text.count("[RRN_1]") == 2
    assert res.token_map["[RRN_1]"] == "800101-1234567"
    assert res.token_map["[RRN_2]"] == "950725-2345678"

    # All 11 distinct phone numbers must map to [PHONE_N]
    phone_values = {v for k, v in res.token_map.items() if k.startswith("[PHONE_")}
    assert phone_values == {
        "01012345678",
        "0119876543",
        "+6561234567",
        "+821012345678",
        "+14155550199",
        "82-51-000-0101",
        "82-10-1234-5678",
        "65-6123-4567",
        "1-415-555-0199",
        "44-20-7946-0958",
        "81-3-1234-5678",
    }

    # Korean bank accounts must STILL map to [ACCOUNT_N], NOT [PHONE_N] or [RRN_N]
    account_values = {v for k, v in res.token_map.items() if k.startswith("[ACCOUNT_")}
    assert account_values == {
        "110-123-456789",
        "1002-123-456789",
        "123-45-678901",
        "301-1234-5678-91",
    }

    # Trailing sentence period after 81-3-1234-5678 must be preserved
    assert "[PHONE_11].\n" in res.masked_text or "].\n" in res.masked_text

    # Lossless round-trip restoration
    assert masker.restore_text(res.masked_text) == sample
    assert restore_pii(res.masked_text, res.token_map) == sample


def test_pii_masker_zero_false_positives_on_uuids_trade_codes_dates_and_money() -> None:
    safe_text = (
        "Idempotency-Key: 550e8400-e29b-41d4-a716-446655440000\n"
        "Numeric-UUID: 12345678-1234-4123-8123-123456789012\n"
        "RFQ: RFQ-2026-001 | Case: CASE-2026-001 | Date: 2026-12-14\n"
        "Parts: HP-200, MP-900, HP-200A-KIT | HS: 8413.60, 9026.20, 8413.60.9000\n"
        "Amounts: $3,800.00 | USD 1,250,000.00 | Unit 82.50 100 200\n"
        "Invalid RRN month/day: 991399-1234567 | Invalid RRN gender: 800101-9234567"
    )
    res = mask_pii(safe_text)
    assert res.redaction_count == 0
    assert res.token_map == {}
    assert res.masked_text == safe_text


# ---------------------------------------------------------------------------
# 2. S2 Integration #1 — extraction_service.py (GeminiStructuredExtractor)
# ---------------------------------------------------------------------------


def test_extraction_service_masks_pii_before_gemini_and_restores_result(
    db_session: Session,
) -> None:
    captured_prompts: list[str] = []

    class _FakeResponse:
        def __init__(self, text: str) -> None:
            self.text = text

    class _FakeModels:
        def generate_content(self, *, model: str, contents: str, config: Any) -> _FakeResponse:
            captured_prompts.append(contents)
            # Simulate Gemini seeing only [EMAIL_1] in the untrusted text and echoing it back
            email_val = "[EMAIL_1]" if "[EMAIL_1]" in contents else "buyer@secretclient.example"
            return _FakeResponse(
                json.dumps(
                    {
                        "customer_name": "Secret Marine Co.",
                        "contact_email": email_val,
                        "incoterms": "FOB Busan",
                        "port_of_discharge": "Singapore",
                        "requested_delivery_text": "4 weeks",
                        "requested_delivery_days": 28,
                        "items": [
                            {
                                "line_no": 1,
                                "raw_description": "Hydraulic Pump HP-200",
                                "extracted_part_number": "HP-200",
                                "quantity": 5,
                                "unit": "EA",
                            }
                        ],
                    }
                )
            )

    class _FakeClient:
        models = _FakeModels()

    raw_rfq_text = (
        "Customer: Secret Marine Co.\n"
        "Email: buyer@secretclient.example\n"
        "Phone: +65-6123-4567\n"
        "IBAN: DE89370400440532013000\n"
        "Item: HP-200 Hydraulic Pump Qty 5 EA FOB Busan"
    )

    extractor = GeminiStructuredExtractor(api_key="test-not-used", client=_FakeClient())

    # 1) Direct call with default pii_masking_enabled=True
    extracted = extractor.extract_customer_rfq(raw_rfq_text)
    assert len(captured_prompts) == 1
    assert "buyer@secretclient.example" not in captured_prompts[0]
    assert "+65-6123-4567" not in captured_prompts[0]
    assert "DE89370400440532013000" not in captured_prompts[0]
    assert "[EMAIL_1]" in captured_prompts[0]
    assert "[PHONE_1]" in captured_prompts[0]
    assert "[ACCOUNT_1]" in captured_prompts[0]
    assert "HP-200" in captured_prompts[0]
    # Restored back to real contact_email for DB persistence!
    assert extracted.contact_email == "buyer@secretclient.example"

    # 2) Direct call with pii_masking_enabled=False passes raw text
    extracted_unmasked = extractor.extract_customer_rfq(raw_rfq_text, pii_masking_enabled=False)
    assert "buyer@secretclient.example" in captured_prompts[1]
    assert extracted_unmasked.contact_email == "buyer@secretclient.example"

    # 3) DocumentExtractionService.analyze honors system_settings['llm_pii_masking_enabled']
    svc = DocumentExtractionService(extractor)
    ocr = OcrResult(
        raw_text=raw_rfq_text,
        extraction_method="PLAIN_TEXT",
        ocr_confidence=100,
    )
    assert is_pii_masking_enabled(db_session) is True
    analysis = svc.analyze(document_type="CUSTOMER_RFQ", ocr_result=ocr, db=db_session)
    assert "buyer@secretclient.example" not in captured_prompts[-1]
    assert "[EMAIL_1]" in captured_prompts[-1]
    assert analysis.extracted_data["contact_email"] == "buyer@secretclient.example"


# ---------------------------------------------------------------------------
# 3. S2 Integration #2 — agent_service.py (Per-run PiiMasker + Toggle)
# ---------------------------------------------------------------------------


def test_agent_service_masks_outbound_pii_restores_tool_args_and_summary(
    db_session: Session,
    staff_token: str,
    manager_token: str,
) -> None:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: (yield db_session)
    app.dependency_overrides[get_erp_client] = _make_mock_erp

    case = RfqCase(
        case_no="CASE-2026-S2",
        raw_customer_name="Arctic Shipping Ltd",
        incoterms="FOB Busan",
    )
    db_session.add(case)
    db_session.commit()
    db_session.refresh(case)

    driver = ScriptedAgentLlmDriver(
        turns=[
            # Turn 1: LLM only sees [EMAIL_1], passes [EMAIL_1] in tool call args
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest(
                        "create_customer_draft",
                        {
                            "company_name": "Arctic Shipping Ltd",
                            "country": "Norway",
                            "contact_name": "Lars Olsen",
                            "contact_email": "[EMAIL_1]",
                            "case_id": case.id,
                        },
                    )
                ],
                total_tokens=40,
            ),
            # Turn 2: LLM writes summary referencing [EMAIL_1] and [PHONE_1]
            AgentLlmTurn(
                text="신규 거래처 초안 생성 완료. 담당자 [EMAIL_1] / [PHONE_1] 확인 요청.",
                total_tokens=25,
            ),
        ]
    )
    app.dependency_overrides[get_agent_llm_driver] = lambda: driver

    with TestClient(app) as client:
        run_resp = client.post(
            "/api/v1/agent/runs",
            headers=_auth_header(staff_token),
            json={
                "case_id": case.id,
                "user_prompt": (
                    "신규 고객 Arctic Shipping Ltd (이메일: lars@arcticshipping.example, "
                    "전화: +47-22-9000-1111, 계좌: 110-999-888777) 초안을 등록해줘."
                ),
                "trigger_source": "USER_CHAT",
            },
        )
        assert run_resp.status_code == 200, run_resp.text
        run_body = run_resp.json()
        assert run_body["run_status"] == "COMPLETED"

        # 1) Turn 1 outbound message sent to LLM NEVER contains raw PII
        turn1_text = driver.calls[0]["messages"][0]["text"]
        assert "lars@arcticshipping.example" not in turn1_text
        assert "+47-22-9000-1111" not in turn1_text
        assert "110-999-888777" not in turn1_text
        assert "[EMAIL_1]" in turn1_text
        assert "[PHONE_1]" in turn1_text
        assert "[ACCOUNT_1]" in turn1_text

        # 2) Tool execution restored [EMAIL_1] -> real email in DB & tool call audit args!
        created_cust = db_session.execute(
            select(Customer).where(Customer.company_name == "Arctic Shipping Ltd")
        ).scalar_one()
        assert created_cust.contact_email == "lars@arcticshipping.example"
        assert run_body["tool_calls"][0]["input_args_json"]["contact_email"] == (
            "lars@arcticshipping.example"
        )

        # 3) Turn 2 outbound tool_response re-masked contact_email to the EXACT SAME [EMAIL_1]
        turn2_msgs = driver.calls[1]["messages"]
        tool_resp_msg = next(m for m in turn2_msgs if "tool_responses" in m)
        draft_resp = tool_resp_msg["tool_responses"][0]["response"]
        assert draft_resp["contact_email"] == "[EMAIL_1]"
        assert "lars@arcticshipping.example" not in json.dumps(tool_resp_msg)

        # 4) Final summary_message restored [EMAIL_1] and [PHONE_1] to original values!
        assert "lars@arcticshipping.example" in run_body["summary_message"]
        assert "+47-22-9000-1111" in run_body["summary_message"]
        assert "[EMAIL_1]" not in run_body["summary_message"]

        # 5) Toggle llm_pii_masking_enabled=False via MANAGER settings PATCH -> unmasked outbound
        patch_resp = client.patch(
            "/api/v1/settings",
            headers=_auth_header(manager_token),
            json={"llm_pii_masking_enabled": False},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["llm_pii_masking_enabled"] is False

        unmasked_driver = ScriptedAgentLlmDriver(
            turns=[AgentLlmTurn(text="완료", total_tokens=10)]
        )
        app.dependency_overrides[get_agent_llm_driver] = lambda: unmasked_driver

        run2 = client.post(
            "/api/v1/agent/runs",
            headers=_auth_header(staff_token),
            json={
                "user_prompt": "문의 이메일 raw@unmasked.example 확인",
                "trigger_source": "USER_CHAT",
            },
        )
        assert run2.status_code == 200, run2.text
        assert "raw@unmasked.example" in unmasked_driver.calls[0]["messages"][0]["text"]


# ---------------------------------------------------------------------------
# 4. S2 Integration #3 + S3 Confidentiality + S4 Audit Logs + Rec #2 Floor
# ---------------------------------------------------------------------------


@pytest.fixture()
def sec_rag_env(
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, SpyEmbeddingDriver, SpyEchoAnswerDriver, Path], None, None]:
    storage_dir = tmp_path / "sec_rag_uploads"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    emb_driver = SpyEmbeddingDriver(query_similarity=0.92)
    ans_driver = SpyEchoAnswerDriver()

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_embedding_driver] = lambda: emb_driver
    app.dependency_overrides[get_rag_answer_driver] = lambda: ans_driver
    app.dependency_overrides[get_erp_client] = _make_mock_erp

    try:
        with TestClient(app) as tc:
            yield tc, emb_driver, ans_driver, storage_dir
    finally:
        get_settings.cache_clear()


def test_s3_restricted_document_blocked_before_disk_and_embedding(
    sec_rag_env: tuple[TestClient, SpyEmbeddingDriver, SpyEchoAnswerDriver, Path],
    manager_token: str,
    db_session: Session,
) -> None:
    client, emb_driver, _ans_driver, storage_dir = sec_rag_env
    pdf_bytes = _make_text_pdf_bytes(["Confidential Cost Table for Marine Pumps HP-200"])

    # 1) RESTRICTED -> 422 RESTRICTED_DOCUMENT_BLOCKED, zero disk/embed/DB side effects
    blocked = client.post(
        "/api/v1/knowledge/documents",
        headers=_auth_header(manager_token),
        files={"file": ("secret_cost_table.pdf", pdf_bytes, "application/pdf")},
        data={
            "title": "기밀 원가표",
            "category": "SALES_POLICY",
            "confidentiality_level": "RESTRICTED",
        },
    )
    assert blocked.status_code == 422, blocked.text
    blocked_body = blocked.json()
    assert blocked_body["code"] == "RESTRICTED_DOCUMENT_BLOCKED"
    assert "RESTRICTED" in blocked_body["message"]
    assert "guidance" in blocked_body["details"]
    assert len(emb_driver.calls) == 0
    assert db_session.execute(select(func.count(KnowledgeDocument.id))).scalar_one() == 0
    assert not (storage_dir / "knowledge").exists() or (
        list((storage_dir / "knowledge").glob("*.pdf")) == []
    )

    # 2) Unknown confidentiality_level -> 422 VALIDATION_ERROR
    invalid = client.post(
        "/api/v1/knowledge/documents",
        headers=_auth_header(manager_token),
        files={"file": ("secret_cost_table.pdf", pdf_bytes, "application/pdf")},
        data={"category": "SALES_POLICY", "confidentiality_level": "TOP_SECRET"},
    )
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "VALIDATION_ERROR"
    assert len(emb_driver.calls) == 0

    # 3) PUBLIC and default (INTERNAL) succeed and persist confidentiality_level
    pub_resp = client.post(
        "/api/v1/knowledge/documents",
        headers=_auth_header(manager_token),
        files={"file": ("public_catalog.pdf", pdf_bytes, "application/pdf")},
        data={
            "title": "공개 카탈로그",
            "category": "PRODUCT_CATALOG",
            "confidentiality_level": "PUBLIC",
        },
    )
    assert pub_resp.status_code == 201, pub_resp.text
    assert pub_resp.json()["confidentiality_level"] == "PUBLIC"

    internal_bytes = (SAMPLE_KNOWLEDGE_DIR / "01_해외영업_업무규정.pdf").read_bytes()
    int_resp = client.post(
        "/api/v1/knowledge/documents",
        headers=_auth_header(manager_token),
        files={"file": ("01_해외영업_업무규정.pdf", internal_bytes, "application/pdf")},
        data={"title": "해외영업 업무규정", "category": "SALES_POLICY"},
    )
    assert int_resp.status_code == 201, int_resp.text
    assert int_resp.json()["confidentiality_level"] == "INTERNAL"

    # List endpoint returns confidentiality_level on all items
    lst = client.get("/api/v1/knowledge/documents", headers=_auth_header(manager_token))
    assert lst.status_code == 200
    levels = {item["title"]: item["confidentiality_level"] for item in lst.json()["items"]}
    assert levels == {"공개 카탈로그": "PUBLIC", "해외영업 업무규정": "INTERNAL"}


def test_s2_rag_masks_embeddings_and_qa_prompt_and_restores_answer(
    sec_rag_env: tuple[TestClient, SpyEmbeddingDriver, SpyEchoAnswerDriver, Path],
    staff_token: str,
    manager_token: str,
) -> None:
    client, emb_driver, ans_driver, _storage_dir = sec_rag_env
    pii_pdf = _make_text_pdf_bytes(
        [
            "TradeFlow Export Settlement Guide for Marine Parts HP-200.",
            "Settlement Desk Email: settlement@tradeflow.example",
            "Hotline Phone: 010-9876-5432",
            "Beneficiary Account No.: 110-456-789012",
        ]
    )

    # 1) Upload -> RETRIEVAL_DOCUMENT embedding call receives ONLY masked PII
    up = client.post(
        "/api/v1/knowledge/documents",
        headers=_auth_header(manager_token),
        files={"file": ("settlement_guide.pdf", pii_pdf, "application/pdf")},
        data={
            "title": "정산 안내서",
            "category": "TRADE_MANUAL",
            "confidentiality_level": "INTERNAL",
        },
    )
    assert up.status_code == 201, up.text
    doc_embed_texts = emb_driver.calls[0]["texts"]
    assert emb_driver.calls[0]["task_type"] == "RETRIEVAL_DOCUMENT"
    joined_doc_embed = "\n".join(doc_embed_texts)
    assert "settlement@tradeflow.example" not in joined_doc_embed
    assert "010-9876-5432" not in joined_doc_embed
    assert "110-456-789012" not in joined_doc_embed
    assert "[EMAIL_1]" in joined_doc_embed
    assert "[PHONE_1]" in joined_doc_embed
    assert "[ACCOUNT_1]" in joined_doc_embed
    assert "HP-200" in joined_doc_embed

    # 2) Query with PII -> RETRIEVAL_QUERY embedding AND generate_answer receive ONLY masked PII,
    #    and answer tokens are restored!
    ans_driver.reply_builder = lambda _prompt: (
        "요청하신 담당자 [EMAIL_1](전화 [PHONE_1]) 및 "
        "정산 담당 [EMAIL_2](전화 [PHONE_2]) 안내입니다."
    )
    q_resp = client.post(
        "/api/v1/knowledge/query",
        headers=_auth_header(staff_token),
        json={
            "question": (
                "고객 담당자 buyer@vessel.example (010-1111-2222) 건 정산 계좌 및 담당자 안내해줘"
            )
        },
    )
    assert q_resp.status_code == 200, q_resp.text
    q_body = q_resp.json()
    assert q_body["has_sufficient_evidence"] is True

    # RETRIEVAL_QUERY text masked
    query_embed_text = emb_driver.calls[1]["texts"][0]
    assert emb_driver.calls[1]["task_type"] == "RETRIEVAL_QUERY"
    assert "buyer@vessel.example" not in query_embed_text
    assert "010-1111-2222" not in query_embed_text
    assert "[EMAIL_1]" in query_embed_text
    assert "[PHONE_1]" in query_embed_text

    # generate_answer prompt masked BOTH user question AND retrieved excerpt
    qa_prompt = ans_driver.calls[0]["prompt"]
    assert "buyer@vessel.example" not in qa_prompt
    assert "010-1111-2222" not in qa_prompt
    assert "settlement@tradeflow.example" not in qa_prompt
    assert "010-9876-5432" not in qa_prompt
    assert "110-456-789012" not in qa_prompt
    assert "[EMAIL_1]" in qa_prompt
    assert "[EMAIL_2]" in qa_prompt
    assert "[ACCOUNT_1]" in qa_prompt

    # Generated answer restored back to real values for authorized operator
    assert "buyer@vessel.example" in q_body["answer"]
    assert "010-1111-2222" in q_body["answer"]
    assert "settlement@tradeflow.example" in q_body["answer"]
    assert "010-9876-5432" in q_body["answer"]
    assert "[EMAIL_1]" not in q_body["answer"]
    assert "[EMAIL_2]" not in q_body["answer"]


def test_s4_rag_audit_logs_recorded_for_api_and_agent_and_manager_only_rbac(
    sec_rag_env: tuple[TestClient, SpyEmbeddingDriver, SpyEchoAnswerDriver, Path],
    staff_token: str,
    manager_token: str,
    db_session: Session,
) -> None:
    client, emb_driver, _ans_driver, _storage_dir = sec_rag_env
    staff_user = db_session.execute(
        select(User).where(User.email == "staff@tradeflow.local")
    ).scalar_one()

    pdf_bytes = _make_text_pdf_bytes(
        ["New customer payment terms: 30% Advance, 70% Prior to Shipment."]
    )
    up = client.post(
        "/api/v1/knowledge/documents",
        headers=_auth_header(manager_token),
        files={"file": ("payment_policy.pdf", pdf_bytes, "application/pdf")},
        data={"title": "결제 규정", "category": "SALES_POLICY"},
    )
    assert up.status_code == 201

    # 1) Turn OFF llm_pii_masking_enabled to prove audit logs STILL mask PII!
    patch_res = client.patch(
        "/api/v1/settings",
        headers=_auth_header(manager_token),
        json={"llm_pii_masking_enabled": False},
    )
    assert patch_res.status_code == 200

    # 2) KNOWLEDGE_API sufficient-evidence query with PII
    emb_driver.query_similarity = 0.88
    q1 = client.post(
        "/api/v1/knowledge/query",
        headers=_auth_header(staff_token),
        json={
            "question": "신규 고객 audit@buyer.example (010-5555-6666) 결제 조건 알려줘",
            "category": "SALES_POLICY",
        },
    )
    assert q1.status_code == 200
    assert q1.json()["has_sufficient_evidence"] is True

    # 3) KNOWLEDGE_API insufficient-evidence query
    emb_driver.query_similarity = 0.25
    q2 = client.post(
        "/api/v1/knowledge/query",
        headers=_auth_header(staff_token),
        json={"question": "구내식당 점심 메뉴는?"},
    )
    assert q2.status_code == 200
    assert q2.json()["has_sufficient_evidence"] is False

    # 4) AGENT_TOOL search_knowledge query with PII
    emb_driver.query_similarity = 0.91
    agent_driver = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest(
                        "search_knowledge",
                        {"query": "담당자 agent@buyer.example 결제 규정 확인", "top_k": 3},
                    )
                ],
                total_tokens=20,
            ),
            AgentLlmTurn(text="확인 완료", total_tokens=10),
        ]
    )
    client.app.dependency_overrides[get_agent_llm_driver] = lambda: agent_driver
    run_res = client.post(
        "/api/v1/agent/runs",
        headers=_auth_header(staff_token),
        json={"user_prompt": "결제 규정 조회해줘", "trigger_source": "USER_CHAT"},
    )
    assert run_res.status_code == 200, run_res.text

    # 5) RBAC check on GET /api/v1/knowledge/audit-logs
    assert client.get("/api/v1/knowledge/audit-logs").status_code == 401
    staff_get = client.get(
        "/api/v1/knowledge/audit-logs",
        headers=_auth_header(staff_token),
    )
    assert staff_get.status_code == 403
    assert staff_get.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # 6) MANAGER can query all audit logs + verify PII NEVER stored raw even with toggle OFF
    mgr_all = client.get(
        "/api/v1/knowledge/audit-logs?page=1&page_size=10",
        headers=_auth_header(manager_token),
    )
    assert mgr_all.status_code == 200, mgr_all.text
    all_body = mgr_all.json()
    assert all_body["total"] == 3
    assert len(all_body["items"]) == 3

    # Verify DB rows directly: zero raw PII in masked_question
    rows = list(
        db_session.execute(select(RagQueryAuditLog).order_by(RagQueryAuditLog.id.asc())).scalars()
    )
    assert len(rows) == 3

    r_api_hit, r_api_miss, r_agent = rows
    assert r_api_hit.source == "KNOWLEDGE_API"
    assert r_api_hit.user_id == staff_user.id
    assert r_api_hit.category_filter == "SALES_POLICY"
    assert r_api_hit.has_sufficient_evidence is True
    assert r_api_hit.citation_count == 1
    assert r_api_hit.pii_redaction_count == 2
    assert "audit@buyer.example" not in r_api_hit.masked_question
    assert "010-5555-6666" not in r_api_hit.masked_question
    assert "[EMAIL_1]" in r_api_hit.masked_question
    assert "[PHONE_1]" in r_api_hit.masked_question

    assert r_api_miss.source == "KNOWLEDGE_API"
    assert r_api_miss.has_sufficient_evidence is False
    assert r_api_miss.citation_count == 0
    assert r_api_miss.cited_documents_json == []

    assert r_agent.source == "AGENT_TOOL"
    assert r_agent.user_id == staff_user.id
    assert r_agent.has_sufficient_evidence is True
    assert r_agent.pii_redaction_count == 1
    assert "agent@buyer.example" not in r_agent.masked_question
    assert "[EMAIL_1]" in r_agent.masked_question

    # 7) Filter by source & has_sufficient_evidence
    agent_only = client.get(
        "/api/v1/knowledge/audit-logs?source=AGENT_TOOL",
        headers=_auth_header(manager_token),
    )
    assert agent_only.status_code == 200
    assert agent_only.json()["total"] == 1
    assert agent_only.json()["items"][0]["source"] == "AGENT_TOOL"

    miss_only = client.get(
        "/api/v1/knowledge/audit-logs?has_sufficient_evidence=false",
        headers=_auth_header(manager_token),
    )
    assert miss_only.status_code == 200
    assert miss_only.json()["total"] == 1
    assert miss_only.json()["items"][0]["has_sufficient_evidence"] is False


def test_rec2_closest_document_similarity_floor_at_0_50(
    sec_rag_env: tuple[TestClient, SpyEmbeddingDriver, SpyEchoAnswerDriver, Path],
    staff_token: str,
    manager_token: str,
) -> None:
    assert CLOSEST_DOCUMENT_MIN_SIMILARITY == 0.50
    client, emb_driver, ans_driver, _storage_dir = sec_rag_env

    pdf_bytes = _make_text_pdf_bytes(["Quotation validity is 30 days and default markup is 25%."])
    up = client.post(
        "/api/v1/knowledge/documents",
        headers=_auth_header(manager_token),
        files={"file": ("quotation_guide.pdf", pdf_bytes, "application/pdf")},
        data={"title": "견적서 작성 지침", "category": "QUOTATION_GUIDE"},
    )
    assert up.status_code == 201

    # Case A: top_similarity = 0.49 (< 0.50 floor) -> closest_document_* MUST be None, plain refusal
    emb_driver.query_similarity = 0.49
    below = client.post(
        "/api/v1/knowledge/query",
        headers=_auth_header(staff_token),
        json={"question": "전혀 무관한 질문입니다"},
    )
    assert below.status_code == 200
    below_body = below.json()
    assert below_body["has_sufficient_evidence"] is False
    assert below_body["citations"] == []
    assert below_body["top_similarity"] == pytest.approx(0.49, abs=1e-3)
    assert below_body["closest_document_title"] is None
    assert below_body["closest_document_name"] is None
    assert below_body["answer"] == INSUFFICIENT_EVIDENCE_ANSWER
    assert len(ans_driver.calls) == 0

    # Case B: top_similarity = 0.58 (>= 0.50 floor, < 0.70 threshold) -> closest doc populated!
    emb_driver.query_similarity = 0.58
    mid = client.post(
        "/api/v1/knowledge/query",
        headers=_auth_header(staff_token),
        json={"question": "견적 유효기간 관련 애매한 질문"},
    )
    assert mid.status_code == 200
    mid_body = mid.json()
    assert mid_body["has_sufficient_evidence"] is False
    assert mid_body["citations"] == []
    assert mid_body["top_similarity"] == pytest.approx(0.58, abs=1e-3)
    assert mid_body["closest_document_title"] == "견적서 작성 지침"
    assert mid_body["closest_document_name"] == "quotation_guide.pdf"
    assert "견적서 작성 지침" in mid_body["answer"]
    assert mid_body["answer"].startswith(INSUFFICIENT_EVIDENCE_ANSWER)
    assert len(ans_driver.calls) == 0  # Hallucination guard: still 0 LLM calls!


def test_pii_masker_handles_trailing_period_emails_and_double_digit_tokens() -> None:
    """Emails followed by periods/ellipsis or multi-part TLDs must mask & restore cleanly."""
    sample = (
        "Please reply to buyer@oceanmarine.example. "
        "이메일은 sales@company.co.kr. 확인 요청, "
        "alt: procurement@acme.com.au, and ...lead@shipyard.io..."
    )
    res = mask_pii(sample)
    assert "buyer@oceanmarine.example" not in res.masked_text
    assert "sales@company.co.kr" not in res.masked_text
    assert "procurement@acme.com.au" not in res.masked_text
    assert "lead@shipyard.io" not in res.masked_text
    assert res.redaction_count == 4
    assert restore_pii(res.masked_text, res.token_map) == sample

    # Verify >= 10 distinct emails restore without [EMAIL_1] clobbering [EMAIL_10]
    many = " ".join(f"user{i}@marine{i}.example." for i in range(1, 13))
    many_res = mask_pii(many)
    assert many_res.redaction_count == 12
    assert "[EMAIL_10]" in many_res.masked_text
    assert "[EMAIL_12]" in many_res.masked_text
    assert restore_pii(many_res.masked_text, many_res.token_map) == many

