"""Real PostgreSQL `pgvector` HNSW integration tests for STEP 7 strictly against `tradeflow_test`.

Verifies:
- `knowledge_chunks.embedding` is `vector(768)` with HNSW `vector_cosine_ops` index.
- Real generated 3-page PDFs from `sample_data/knowledge/` index into PostgreSQL `knowledge_chunks`.
- Native `pgvector` cosine distance query via `POST /api/v1/knowledge/query` returns exact
  citations (`document_name`, `page_number`, `similarity_score`, `excerpt`).
- Out-of-domain query triggers strict hallucination blocking (`has_sufficient_evidence=False`,
  `citations=[]`, LLM called 0 times).
- Duplicate SHA-256 upload returns `409 DUPLICATE_KNOWLEDGE_DOCUMENT`.
- `DELETE /api/v1/knowledge/documents/{id}` triggers PostgreSQL `ON DELETE CASCADE` on
  `knowledge_chunks` and removes the stored file from disk.
- Agent `search_knowledge` tool hits real PostgreSQL `pgvector` RAG (`source="pgvector_rag"`).
- `alembic check` exits 0 and dev `tradeflow` DB remains 100% untouched.
"""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.core.security import create_access_token
from app.db import get_db
from app.main import create_app
from app.models.enums import UserRole
from app.models.master import User
from app.models.operations import KnowledgeChunk, KnowledgeDocument
from app.services.agent_service import (
    AgentLlmTurn,
    AgentToolCallRequest,
    get_agent_llm_driver,
)
from app.services.erp_client import ErpClient, get_erp_client
from app.services.rag_service import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    get_embedding_driver,
    get_rag_answer_driver,
)
from tests.pg_test_utils import (
    ensure_postgres_or_skip_or_fail,
    ensure_test_database_ready,
    resolve_test_pg_url,
    run_alembic_against,
    truncate_and_reseed,
)
from tests.test_step6_agent import ScriptedAgentLlmDriver
from tests.test_step7_rag import (
    SAMPLE_KNOWLEDGE_DIR,
    SAMPLE_KNOWLEDGE_FILES,
    DeterministicTopicEmbeddingDriver,
    SpyRagAnswerDriver,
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
                "products_cache",
                "knowledge_documents",
                "knowledge_chunks",
                "agent_runs",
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


def _mock_pg_erp() -> ErpClient:
    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [], "total": 0})

    return ErpClient(
        base_url="http://mock-erp.pgtest7:8001",
        api_key="pg-test-key",
        timeout=2.0,
        transport=httpx.MockTransport(_handler),
    )


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module")
def pg_step7_env() -> Generator[tuple[sessionmaker[Session], dict[str, int]], None, None]:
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
            f"Dev database was mutated during STEP 7 PG tests! "
            f"before={dev_before} after={dev_after}"
        )


def test_postgres_step7_pgvector_hnsw_rag_end_to_end(
    pg_step7_env: tuple[sessionmaker[Session], dict[str, int]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionTesting, _dev_before = pg_step7_env
    truncate_and_reseed(SessionTesting, db_url=TEST_PG_URL)

    # 1) Verify pgvector column type & HNSW cosine index in PostgreSQL
    with SessionTesting() as db:
        col_type = db.execute(
            text(
                "SELECT format_type(a.atttypid, a.atttypmod) "
                "FROM pg_attribute a "
                "JOIN pg_class c ON c.oid = a.attrelid "
                "WHERE c.relname = 'knowledge_chunks' AND a.attname = 'embedding'"
            )
        ).scalar_one()
        assert col_type == "vector(768)"

        hnsw_def = db.execute(
            text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE tablename = 'knowledge_chunks' "
                "AND indexname = 'idx_knowledge_chunks_embedding_hnsw'"
            )
        ).scalar_one()
        assert "USING hnsw" in hnsw_def
        assert "vector_cosine_ops" in hnsw_def

        manager = db.execute(
            select(User).where(User.email == "manager@tradeflow.local")
        ).scalar_one()
        staff = db.execute(
            select(User).where(User.email == "staff@tradeflow.local")
        ).scalar_one()
        manager_token, _ = create_access_token(
            user_id=manager.id, email=manager.email, role=UserRole.MANAGER
        )
        staff_token, _ = create_access_token(
            user_id=staff.id, email=staff.email, role=UserRole.STAFF
        )

    storage_dir = tmp_path / "pg_rag_uploads"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    emb_driver = DeterministicTopicEmbeddingDriver()
    ans_driver = SpyRagAnswerDriver()
    agent_driver_holder: dict[str, Any] = {}

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        db = SessionTesting()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_embedding_driver] = lambda: emb_driver
    app.dependency_overrides[get_rag_answer_driver] = lambda: ans_driver
    app.dependency_overrides[get_erp_client] = _mock_pg_erp
    app.dependency_overrides[get_agent_llm_driver] = lambda: agent_driver_holder["driver"]

    try:
        with TestClient(app) as client:
            # 2) Upload all 5 real generated sample PDFs into PostgreSQL knowledge_chunks
            uploaded_ids: dict[str, int] = {}
            for filename, title, category in SAMPLE_KNOWLEDGE_FILES:
                pdf_bytes = (SAMPLE_KNOWLEDGE_DIR / filename).read_bytes()
                res = client.post(
                    "/api/v1/knowledge/documents",
                    headers=_auth_header(manager_token),
                    files={"file": (filename, pdf_bytes, "application/pdf")},
                    data={"title": title, "category": category},
                )
                assert res.status_code == 201, res.text
                body = res.json()
                assert body["page_count"] == 3
                assert body["chunk_count"] == 9
                assert body["index_status"] == "INDEXED"
                uploaded_ids[filename] = body["knowledge_doc_id"]

            # Verify 5 documents and 45 clause-level vector(768) chunks stored in PostgreSQL
            with SessionTesting() as db:
                assert db.execute(select(func.count(KnowledgeDocument.id))).scalar_one() == 5
                assert db.execute(select(func.count(KnowledgeChunk.id))).scalar_one() == 45
                sample_chunk = db.execute(select(KnowledgeChunk).limit(1)).scalar_one()
                assert isinstance(sample_chunk.metadata_json, dict)
                assert bool(sample_chunk.metadata_json.get("section_heading"))

            # Duplicate SHA-256 upload -> 409 DUPLICATE_KNOWLEDGE_DOCUMENT
            dup = client.post(
                "/api/v1/knowledge/documents",
                headers=_auth_header(manager_token),
                files={
                    "file": (
                        "01_해외영업_업무규정.pdf",
                        (SAMPLE_KNOWLEDGE_DIR / "01_해외영업_업무규정.pdf").read_bytes(),
                        "application/pdf",
                    )
                },
                data={"category": "SALES_POLICY"},
            )
            assert dup.status_code == 409
            assert dup.json()["code"] == "DUPLICATE_KNOWLEDGE_DOCUMENT"

            # 3) Out-of-domain native pgvector query -> hallucination blocked, 0 LLM calls
            ood = client.post(
                "/api/v1/knowledge/query",
                headers=_auth_header(staff_token),
                json={"question": "우주선 부품 수출 규정과 NASA 인증 절차 알려줘"},
            )
            assert ood.status_code == 200, ood.text
            ood_body = ood.json()
            assert ood_body["has_sufficient_evidence"] is False
            assert ood_body["citations"] == []
            assert ood_body["answer"].startswith(INSUFFICIENT_EVIDENCE_ANSWER)
            assert ood_body["top_similarity"] < 0.70
            assert ood_body["closest_document_title"] is not None
            assert ood_body["closest_document_name"] is not None
            assert ood_body["closest_document_title"] in ood_body["answer"]
            assert len(ans_driver.calls) == 0

            # 4) In-domain native pgvector queries -> exact document + page citations
            q_new_cust = client.post(
                "/api/v1/knowledge/query",
                headers=_auth_header(staff_token),
                json={"question": "신규 해외거래처 결제 조건 선금 30% 규정"},
            )
            assert q_new_cust.status_code == 200, q_new_cust.text
            b1 = q_new_cust.json()
            assert b1["has_sufficient_evidence"] is True
            cited_pairs = {(c["document_name"], c["page_number"]) for c in b1["citations"]}
            assert ("01_해외영업_업무규정.pdf", 3) in cited_pairs
            assert ("04_거래처_관리지침.pdf", 2) in cited_pairs
            sales_cit = next(
                c for c in b1["citations"] if c["document_name"] == "01_해외영업_업무규정.pdf"
            )
            assert sales_cit["page_number"] == 3
            assert sales_cit["similarity_score"] >= 0.70
            assert len(ans_driver.calls) == 1

            q_margin = client.post(
                "/api/v1/knowledge/query",
                headers=_auth_header(staff_token),
                json={"question": "최저 매출총이익률 15.00% 저마진 예외 승인 절차"},
            )
            assert q_margin.status_code == 200, q_margin.text
            b2 = q_margin.json()
            assert b2["has_sufficient_evidence"] is True
            assert b2["citations"][0]["document_name"] == "02_견적서_작성_지침.pdf"
            assert b2["citations"][0]["page_number"] == 1
            assert len(ans_driver.calls) == 2

            # 5) Agent `search_knowledge` tool hits real PostgreSQL pgvector RAG
            agent_driver_holder["driver"] = ScriptedAgentLlmDriver(
                turns=[
                    AgentLlmTurn(
                        tool_calls=[
                            AgentToolCallRequest(
                                "search_knowledge",
                                {"query": "MP-900 Rhine Marine 9026.20 단가 미등록", "top_k": 3},
                            ),
                            AgentToolCallRequest(
                                "search_knowledge",
                                {"query": "비트코인 결제 환전 방법", "top_k": 3},
                            ),
                        ],
                        total_tokens=40,
                    ),
                    AgentLlmTurn(
                        text="MP-900 카탈로그 제조사 확인 완료, 비트코인 관련 규정 없음.",
                        total_tokens=20,
                    ),
                ]
            )
            agent_res = client.post(
                "/api/v1/agent/runs",
                headers=_auth_header(staff_token),
                json={
                    "user_prompt": "MP-900 제조사와 비트코인 결제 규정을 확인해줘.",
                    "trigger_source": "USER_CHAT",
                },
            )
            assert agent_res.status_code == 200, agent_res.text
            agent_body = agent_res.json()
            assert agent_body["run_status"] == "COMPLETED"
            t0 = agent_body["tool_calls"][0]["output_result_json"]
            assert t0["source"] == "pgvector_rag"
            assert t0["has_sufficient_evidence"] is True
            assert t0["matches"] == t0["results"]
            assert t0["results"][0]["document_name"] == "03_품목_카탈로그.pdf"
            assert t0["results"][0]["page_number"] == 3

            t1 = agent_body["tool_calls"][1]["output_result_json"]
            assert t1["source"] == "pgvector_rag"
            assert t1["has_sufficient_evidence"] is False
            assert t1["results"] == []
            assert t1["matches"] == []

            # 6) DELETE -> PostgreSQL ON DELETE CASCADE deletes 9 chunks & removes stored file
            target_doc_id = uploaded_ids["03_품목_카탈로그.pdf"]
            del_res = client.delete(
                f"/api/v1/knowledge/documents/{target_doc_id}",
                headers=_auth_header(manager_token),
            )
            assert del_res.status_code == 200, del_res.text
            assert del_res.json() == {"deleted": True, "knowledge_doc_id": target_doc_id}

            with SessionTesting() as db:
                assert db.execute(select(func.count(KnowledgeDocument.id))).scalar_one() == 4
                assert db.execute(select(func.count(KnowledgeChunk.id))).scalar_one() == 36
                remaining_for_doc = db.execute(
                    select(func.count(KnowledgeChunk.id)).where(
                        KnowledgeChunk.knowledge_document_id == target_doc_id
                    )
                ).scalar_one()
                assert remaining_for_doc == 0

            assert len(list((storage_dir / "knowledge").glob("*.pdf"))) == 4

        # 7) Alembic schema drift check exits 0
        alembic_res = run_alembic_against(TEST_PG_URL, "check")
        assert alembic_res.returncode == 0, (
            f"alembic check failed:\n{alembic_res.stdout}\n{alembic_res.stderr}"
        )
    finally:
        get_settings.cache_clear()
