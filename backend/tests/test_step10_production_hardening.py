"""STEP 10 Production Hardening & Startup Security Guard tests."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Generator
from pathlib import Path
from types import ModuleType

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import (
    DEFAULT_DEV_ERP_API_KEY,
    DEFAULT_DEV_JWT_SECRET,
    Settings,
    get_settings,
    validate_production_security,
)
from app.core.security import verify_password
from app.db import get_db
from app.main import create_app
from app.models.enums import UserRole
from app.models.master import User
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


def _load_create_admin_module() -> ModuleType:
    """Dynamically load scripts/create_admin.py across host and Docker container paths."""
    resolved = Path(__file__).resolve()
    candidates = (
        resolved.parents[2] / "scripts" / "create_admin.py",
        resolved.parents[1] / "scripts" / "create_admin.py",
        Path("/app/scripts/create_admin.py"),
    )
    script_path = next((p for p in candidates if p.is_file()), candidates[0])
    spec = importlib.util.spec_from_file_location("tradeflow_create_admin", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["tradeflow_create_admin"] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop("tradeflow_create_admin", None)
    return module


@pytest.mark.parametrize(
    "weak_password",
    [
        "",
        "Short1!aB",  # < 12 chars
        "alllowercase1234!",  # missing uppercase
        "ALLUPPERCASE1234!",  # missing lowercase
        "NoDigitsHere!!Aa",  # missing digit
        "NoSpecialChar1234",  # missing special character
        "SpaceOnly 1234Ab",  # whitespace alone is not a special character
        "Manager1234!",  # known local demo password
        "manager1234!",  # known local demo password (lowercase)
        "MANAGER1234!",  # known local demo password (uppercase)
        "Staff1234!",  # known local demo password
        "staff1234!",  # known local demo password (lowercase)
        "A" * 70 + "a1!",  # exceeds bcrypt 72-byte limit
    ],
)
def test_validate_admin_password_rejects_weak_and_demo_passwords(weak_password: str) -> None:
    """validate_admin_password rejects short, low-complexity, oversized, and demo passwords."""
    mod = _load_create_admin_module()
    with pytest.raises(ValueError) as exc_info:
        mod.validate_admin_password(weak_password)
    # Plaintext password must never be echoed back in error messages
    if weak_password.strip():
        assert weak_password not in str(exc_info.value)


def test_validate_admin_password_accepts_strong_password() -> None:
    """validate_admin_password accepts passwords >=12 chars meeting all 4 character classes."""
    mod = _load_create_admin_module()
    strong = "Tr@deFl0w!Prod2026#Admin"
    assert mod.validate_admin_password(strong) == strong


def test_create_admin_user_creates_rejects_duplicate_and_updates_password(
    db_session: Session,
) -> None:
    """create_admin_user creates a MANAGER with bcrypt hash, guards duplicates, and rotates."""
    mod = _load_create_admin_module()
    initial_pw = "Tr@deFl0w!Prod2026#Init"
    rotated_pw = "Tr@deFl0w!Prod2026#Next"

    # 1) Create new MANAGER account with email normalization
    user, created = mod.create_admin_user(
        db_session,
        email="  Admin.Prod@TradeFlow.Example  ",
        password=initial_pw,
        full_name="Production Director",
        role="MANAGER",
    )
    assert created is True
    assert user.id is not None
    assert user.email == "admin.prod@tradeflow.example"
    assert user.full_name == "Production Director"
    assert user.role == UserRole.MANAGER
    assert user.is_active is True
    assert user.password_hash != initial_pw
    assert user.password_hash.startswith("$2")
    assert verify_password(initial_pw, user.password_hash) is True

    # 2) Duplicate without update_password raises without overwriting existing hash
    with pytest.raises(mod.AdminUserExistsError, match="already exists"):
        mod.create_admin_user(
            db_session,
            email="ADMIN.PROD@tradeflow.example",
            password=rotated_pw,
            update_password=False,
        )
    persisted = db_session.execute(
        select(User).where(User.email == "admin.prod@tradeflow.example")
    ).scalar_one()
    assert verify_password(initial_pw, persisted.password_hash) is True
    assert verify_password(rotated_pw, persisted.password_hash) is False

    # 3) Deactivate account, then update_password=True rotates hash AND re-activates user
    persisted.is_active = False
    db_session.commit()

    updated, created_again = mod.create_admin_user(
        db_session,
        email="admin.prod@tradeflow.example",
        password=rotated_pw,
        update_password=True,
    )
    assert created_again is False
    assert updated.id == user.id
    assert updated.is_active is True
    assert updated.full_name == "Production Director"
    assert updated.role == UserRole.MANAGER
    assert verify_password(rotated_pw, updated.password_hash) is True
    assert verify_password(initial_pw, updated.password_hash) is False


# ---------------------------------------------------------------------------
# H1 — Production PII Masking Fail-Closed Guard Tests
# ---------------------------------------------------------------------------


def _set_valid_prod_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", STRONG_PROD_JWT)
    monkeypatch.setenv("ERP_API_KEY", STRONG_PROD_ERP_KEY)
    monkeypatch.setenv("TRADEFLOW_DB_URL", STRONG_PROD_DB_URL)
    monkeypatch.setenv("ERP_SIMULATION_ENABLED", "false")
    monkeypatch.setenv("CORS_ORIGINS", STRONG_PROD_CORS)
    get_settings.cache_clear()


def test_h1_production_settings_patch_rejects_disabling_pii_masking_with_422(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PATCH /api/v1/settings rejecting llm_pii_masking_enabled=False in APP_ENV=production."""
    from app.core.security import create_access_token

    _set_valid_prod_env(monkeypatch)
    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    manager = db_session.execute(
        select(User).where(User.role == UserRole.MANAGER).limit(1)
    ).scalar_one()
    prod_mgr_token, _ = create_access_token(
        user_id=manager.id,
        email=manager.email,
        role=manager.role,
    )
    mgr_headers = {"Authorization": f"Bearer {prod_mgr_token}"}

    try:
        with TestClient(app) as tc:
            # Attempting to disable PII masking in production returns 422
            bad_res = tc.patch(
                "/api/v1/settings",
                headers=mgr_headers,
                json={"llm_pii_masking_enabled": False},
            )
            assert bad_res.status_code == 422, bad_res.text
            assert bad_res.json()["code"] == "PRODUCTION_PII_MASKING_REQUIRED"

            # Keeping it True still succeeds
            ok_res = tc.patch(
                "/api/v1/settings",
                headers=mgr_headers,
                json={"llm_pii_masking_enabled": True},
            )
            assert ok_res.status_code == 200, ok_res.text
            assert ok_res.json()["llm_pii_masking_enabled"] is True
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_h1_production_pii_masking_enforced_across_all_llm_paths_even_when_db_false(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even if DB system_settings row is forced False, APP_ENV=production masks all LLM paths."""
    import httpx

    from app.models.cases import RfqCase
    from app.models.operations import KnowledgeChunk, KnowledgeDocument, SystemSetting
    from app.services.agent_service import AgentLlmTurn, run_agent
    from app.services.erp_client import ErpClient
    from app.services.extraction_service import (
        CustomerRfqExtracted,
        CustomerRfqItemExtracted,
        DocumentExtractionService,
    )
    from app.services.ocr_service import OcrResult
    from app.services.pii_masking import is_pii_masking_enabled
    from app.services.rag_service import _encode_embedding_for_db, query_knowledge
    from tests.test_step6_agent import ScriptedAgentLlmDriver

    # 1. Force DB row llm_pii_masking_enabled = False directly
    setting_row = db_session.execute(
        select(SystemSetting).where(SystemSetting.key == "llm_pii_masking_enabled")
    ).scalar_one_or_none()
    if setting_row is None:
        setting_row = SystemSetting(
            key="llm_pii_masking_enabled",
            value_json=False,
            description="Forced false for production test",
        )
    else:
        setting_row.value_json = False
    db_session.add(setting_row)
    db_session.commit()

    # 1b. Non-production DB read failure fails closed to True
    class _BrokenSession:
        def execute(self, *_args: object, **_kwargs: object) -> object:
            raise RuntimeError("Simulated DB connection drop")

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("LLM_PII_MASKING_ENABLED", "false")
    get_settings.cache_clear()
    assert is_pii_masking_enabled(db_session) is False
    assert is_pii_masking_enabled(_BrokenSession()) is True  # type: ignore[arg-type]

    # 2. Switch to production with env flag also False -> MUST ALWAYS return True!
    _set_valid_prod_env(monkeypatch)
    monkeypatch.setenv("LLM_PII_MASKING_ENABLED", "false")
    get_settings.cache_clear()

    raw_email = "ceo@secretprod.example"
    raw_phone = "+82-10-9999-8888"

    try:
        assert is_pii_masking_enabled(db_session) is True

        # 2a. Extraction path receives masked [EMAIL_1] / [PHONE_1] with ZERO raw PII
        captured_extract_texts: list[str] = []

        class _CapturingExtractor:
            def extract_customer_rfq(
                self, raw_text: str, *, model_name: str | None = None
            ) -> CustomerRfqExtracted:
                captured_extract_texts.append(raw_text)
                return CustomerRfqExtracted(
                    customer_name="Secret Prod Marine",
                    contact_email="[EMAIL_1]",
                    incoterms="FOB Busan",
                    items=[
                        CustomerRfqItemExtracted(
                            line_no=1,
                            extracted_part_number="HP-200",
                            raw_description="Hydraulic Pump HP-200",
                            quantity=5,
                            unit="EA",
                        )
                    ],
                )

            def extract_supplier_quote(
                self, raw_text: str, *, model_name: str | None = None
            ) -> object:
                raise NotImplementedError

        ext_svc = DocumentExtractionService(_CapturingExtractor())  # type: ignore[arg-type]
        analysis = ext_svc.analyze(
            document_type="CUSTOMER_RFQ",
            ocr_result=OcrResult(
                raw_text=f"Customer RFQ contact {raw_email}, Tel: {raw_phone}, Part HP-200 Qty 5",
                extraction_method="PLAIN_TEXT",
                ocr_confidence=100,
            ),
            db=db_session,
        )
        assert len(captured_extract_texts) == 1
        assert raw_email not in captured_extract_texts[0]
        assert raw_phone not in captured_extract_texts[0]
        assert "[EMAIL_1]" in captured_extract_texts[0]
        assert "[PHONE_1]" in captured_extract_texts[0]
        assert analysis.extracted_data["contact_email"] == raw_email

        # 2b. RAG embedding & QA LLM path receives masked [EMAIL_1] / [PHONE_1] with ZERO raw PII
        vec = [0.0] * 768
        vec[0] = 1.0
        kdoc = KnowledgeDocument(
            title="Prod Policy",
            category="SALES_POLICY",
            original_filename="prod_policy.pdf",
            storage_path="/tmp/prod_policy.pdf",
            file_sha256="p" * 64,
            page_count=1,
            chunk_count=1,
            index_status="INDEXED",
        )
        db_session.add(kdoc)
        db_session.flush()
        db_session.add(
            KnowledgeChunk(
                knowledge_document_id=kdoc.id,
                page_number=1,
                chunk_index=0,
                content=f"Export compliance officer contact: {raw_email} / {raw_phone}.",
                token_count=12,
                embedding=_encode_embedding_for_db(db_session, vec),
                metadata_json={"document_name": "prod_policy.pdf", "page_number": 1},
            )
        )
        db_session.commit()

        captured_embed_inputs: list[str] = []
        captured_qa_prompts: list[str] = []

        class _CapturingEmbedDriver:
            def embed_texts(
                self,
                texts: list[str],
                *,
                task_type: str = "RETRIEVAL_QUERY",
                output_dimensionality: int = 768,
                **_kwargs: object,
            ) -> list[list[float]]:
                captured_embed_inputs.extend(texts)
                return [list(vec) for _ in texts]

        class _CapturingQaDriver:
            def generate_answer(
                self,
                *,
                system_instruction: str,
                prompt: str,
                model_name: str,
                timeout_seconds: float,
            ) -> str:
                captured_qa_prompts.append(prompt)
                return "Contact [EMAIL_1] or [PHONE_1] per policy."

        qa_res = query_knowledge(
            db_session,
            question=f"Who handles export compliance for {raw_email} ({raw_phone})?",
            embedding_driver=_CapturingEmbedDriver(),  # type: ignore[arg-type]
            rag_answer_driver=_CapturingQaDriver(),  # type: ignore[arg-type]
        )
        assert captured_embed_inputs
        for emb_text in captured_embed_inputs:
            assert raw_email not in emb_text
            assert raw_phone not in emb_text
            assert "[EMAIL_1]" in emb_text
            assert "[PHONE_1]" in emb_text
        assert len(captured_qa_prompts) == 1
        assert raw_email not in captured_qa_prompts[0]
        assert raw_phone not in captured_qa_prompts[0]
        assert "[EMAIL_1]" in captured_qa_prompts[0]
        assert "[PHONE_1]" in captured_qa_prompts[0]
        assert raw_email in qa_res.answer
        assert raw_phone in qa_res.answer

        # 2c. Agent path receives masked [EMAIL_1] / [PHONE_1] with ZERO raw PII
        case = RfqCase(
            case_no="CASE-2026-PROD-H1",
            raw_customer_name="Prod Masking Customer",
            incoterms="FOB Busan",
        )
        db_session.add(case)
        db_session.commit()
        db_session.refresh(case)

        agent_driver = ScriptedAgentLlmDriver(
            turns=[
                AgentLlmTurn(
                    text="Confirmed contact [EMAIL_1] and [PHONE_1].",
                    total_tokens=15,
                )
            ]
        )
        dummy_erp = ErpClient(
            base_url="http://mock-erp.test:8001",
            api_key=STRONG_PROD_ERP_KEY,
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"items": []})),
        )
        run = run_agent(
            db_session,
            case_id=case.id,
            user_prompt=f"Reach buyer at {raw_email} or {raw_phone}.",
            trigger_source="USER_CHAT",
            current_user=None,
            erp_client=dummy_erp,
            llm_driver=agent_driver,
        )
        outbound_agent_text = agent_driver.calls[0]["messages"][0]["text"]
        assert raw_email not in outbound_agent_text
        assert raw_phone not in outbound_agent_text
        assert "[EMAIL_1]" in outbound_agent_text
        assert "[PHONE_1]" in outbound_agent_text
        assert run.summary_message is not None
        assert raw_email in run.summary_message
        assert raw_phone in run.summary_message
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# H2 — Unattached (case_id=None) Agent Run Read-Only Tool Restriction Tests
# ---------------------------------------------------------------------------


def test_h2_unattached_agent_blocks_case_scoped_tools_and_allows_readonly_tools(
    db_session: Session,
) -> None:
    """Unattached (case_id=None) runs block case-scoped tools with CASE_CONTEXT_REQUIRED."""
    import httpx

    from app.models.agent import AgentToolCall, EmailDraft, PendingClarification
    from app.models.cases import Document, RfqCase, RfqCaseItem
    from app.models.enums import DocumentType
    from app.models.master import Customer, ProductCache
    from app.models.procurement import SupplierRfq
    from app.services.agent_service import (
        AgentLlmTurn,
        AgentToolCallRequest,
        run_agent,
    )
    from app.services.agent_tools import (
        UNATTACHED_ALLOWED_TOOL_NAMES,
        build_gemini_tool_declarations,
    )
    from app.services.erp_client import ErpClient
    from tests.test_step6_agent import ScriptedAgentLlmDriver

    # 1. Verify Gemini tool declarations for unattached runs ONLY expose safe read-only tools
    unattached_decls = build_gemini_tool_declarations(case_bound=False)
    assert {d.name for d in unattached_decls} == set(UNATTACHED_ALLOWED_TOOL_NAMES)
    assert set(UNATTACHED_ALLOWED_TOOL_NAMES) == {
        "search_knowledge",
        "search_customer",
        "search_product",
    }

    # 2. Seed 2 synthetic cases with items + document
    ocean = db_session.execute(
        select(Customer).where(Customer.company_name == "Ocean Marine Engineering")
    ).scalar_one()
    sg300 = db_session.execute(
        select(ProductCache).where(ProductCache.part_number == "SG-300")
    ).scalar_one()

    case1 = RfqCase(
        case_no="CASE-2026-H2-001",
        customer_id=ocean.id,
        raw_customer_name=ocean.company_name,
        incoterms="FOB Busan",
    )
    case2 = RfqCase(
        case_no="CASE-2026-H2-002",
        customer_id=ocean.id,
        raw_customer_name=ocean.company_name,
        incoterms="FOB Busan",
    )
    db_session.add_all([case1, case2])
    db_session.flush()

    item1 = RfqCaseItem(
        case_id=case1.id,
        line_no=1,
        product_cache_id=sg300.id,
        raw_part_number="SG-300",
        raw_product_name="Shaft Seal Gasket SG-300",
        quantity=5,
        unit="EA",
        fulfillment_source="PENDING",
    )
    item2 = RfqCaseItem(
        case_id=case2.id,
        line_no=1,
        product_cache_id=sg300.id,
        raw_part_number="SG-300",
        raw_product_name="Shaft Seal Gasket SG-300",
        quantity=8,
        unit="EA",
        fulfillment_source="PENDING",
    )
    doc1 = Document(
        case_id=case1.id,
        document_type=DocumentType.CUSTOMER_RFQ,
        original_filename="h2_case1.pdf",
        storage_path="/tmp/h2_case1.pdf",
        mime_type="application/pdf",
        file_size_bytes=256,
        file_sha256="h" * 64,
        extracted_json={"customer_name": "Ocean Marine Engineering"},
    )
    db_session.add_all([item1, item2, doc1])
    db_session.commit()
    db_session.refresh(case1)
    db_session.refresh(case2)
    db_session.refresh(item1)
    db_session.refresh(item2)
    db_session.refresh(doc1)

    customers_before = db_session.query(Customer).count()
    srfqs_before = db_session.query(SupplierRfq).count()
    clars_before = db_session.query(PendingClarification).count()
    drafts_before = db_session.query(EmailDraft).count()

    def _erp_handler(req: httpx.Request) -> httpx.Response:
        sg_item = {
            "product_id": sg300.erp_product_id,
            "part_number": "SG-300",
            "on_hand_qty": 100,
            "reserved_qty": 0,
            "available_qty": 100,
            "avg_purchase_price": "18.00",
            "updated_at": "2026-12-14T00:00:00Z",
        }
        if req.url.path == "/erp/v1/inventory":
            return httpx.Response(200, json={"items": [sg_item]})
        if req.url.path == "/erp/v1/inventory/SG-300":
            return httpx.Response(200, json=sg_item)
        return httpx.Response(200, json={"items": []})

    erp_client = ErpClient(
        base_url="http://mock-erp.h2.test:8001",
        api_key="test-h2-key",
        transport=httpx.MockTransport(_erp_handler),
    )

    # 3. Unattached run (case_id=None): case-scoped/mutating tools BLOCKED, read-only tools SUCCEED
    unattached_driver = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest("check_inventory", {"case_id": case1.id}),
                    AgentToolCallRequest("request_supplier_quote", {"case_id": case1.id}),
                    AgentToolCallRequest("analyze_document", {"document_id": doc1.id}),
                    AgentToolCallRequest("calculate_price", {"case_id": case1.id}),
                    AgentToolCallRequest("create_customer_draft", {"company_name": "Rogue Buyer"}),
                    AgentToolCallRequest("search_knowledge", {"query": "HP-200"}),
                    AgentToolCallRequest("search_product", {"query": "SG-300"}),
                    AgentToolCallRequest("search_customer", {"query": "Ocean"}),
                ],
                total_tokens=40,
            ),
            AgentLlmTurn(text="Completed unattached read-only lookup.", total_tokens=15),
        ]
    )
    unattached_run = run_agent(
        db_session,
        case_id=None,
        user_prompt="Look up SG-300 and Ocean Marine policy.",
        trigger_source="USER_CHAT",
        current_user=None,
        erp_client=erp_client,
        llm_driver=unattached_driver,
    )
    assert unattached_run.run_status == "COMPLETED"
    unattached_calls = list(
        db_session.execute(
            select(AgentToolCall)
            .where(AgentToolCall.agent_run_id == unattached_run.id)
            .order_by(AgentToolCall.step_no.asc())
        ).scalars()
    )
    assert len(unattached_calls) == 8

    # First 5 (case-scoped/mutating) MUST be BLOCKED with CASE_CONTEXT_REQUIRED
    for blocked_tc in unattached_calls[:5]:
        assert blocked_tc.status == "BLOCKED", blocked_tc.tool_name
        assert blocked_tc.output_result_json is not None
        assert blocked_tc.output_result_json["blocked"] is True
        assert blocked_tc.output_result_json["code"] == "CASE_CONTEXT_REQUIRED"

    # Last 3 (general read-only) MUST succeed cleanly
    for ok_tc in unattached_calls[5:]:
        assert ok_tc.status == "SUCCESS", (ok_tc.tool_name, ok_tc.error_message)

    # Zero mutations performed by blocked calls
    db_session.refresh(item1)
    assert item1.fulfillment_source == "PENDING"
    assert db_session.query(Customer).count() == customers_before
    assert db_session.query(SupplierRfq).count() == srfqs_before
    assert db_session.query(PendingClarification).count() == clars_before
    assert db_session.query(EmailDraft).count() == drafts_before

    # 4. Attached run (case_id=case1.id): case1 succeeds while case2 remains BLOCKED
    attached_driver = ScriptedAgentLlmDriver(
        turns=[
            AgentLlmTurn(
                tool_calls=[
                    AgentToolCallRequest("check_inventory", {"case_id": case1.id}),
                    AgentToolCallRequest("check_inventory", {"case_id": case2.id}),
                ],
                total_tokens=30,
            ),
            AgentLlmTurn(text="Checked attached case only.", total_tokens=10),
        ]
    )
    attached_run = run_agent(
        db_session,
        case_id=case1.id,
        user_prompt="Check inventory for attached case.",
        trigger_source="USER_CHAT",
        current_user=None,
        erp_client=erp_client,
        llm_driver=attached_driver,
    )
    attached_calls = list(
        db_session.execute(
            select(AgentToolCall)
            .where(AgentToolCall.agent_run_id == attached_run.id)
            .order_by(AgentToolCall.step_no.asc())
        ).scalars()
    )
    assert len(attached_calls) == 2
    assert attached_calls[0].status == "SUCCESS"
    assert attached_calls[1].status == "BLOCKED"
    assert attached_calls[1].output_result_json is not None
    assert attached_calls[1].output_result_json["code"] == "CROSS_CASE_ACCESS_BLOCKED"

    db_session.refresh(item1)
    db_session.refresh(item2)
    assert item1.fulfillment_source == "INVENTORY"
    assert item2.fulfillment_source == "PENDING"


