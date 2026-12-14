#!/usr/bin/env python3
"""Reproducible RAG similarity threshold tuning script against `tradeflow_test` + real Gemini.

Indexes all 5 sample internal knowledge PDFs from `sample_data/knowledge/` using real
`gemini-embedding-2` (768d) into the isolated `tradeflow_test` PostgreSQL database
(enforced via `assert_safe_test_db_url`), then evaluates 8 in-domain queries and
5 out-of-domain queries to measure cosine similarity separation and recommend
`rag_similarity_threshold`.

Usage:
    GEMINI_API_KEY=... backend/.venv/bin/python scripts/tune_rag_threshold.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
KNOWLEDGE_DIR = REPO_ROOT / "sample_data" / "knowledge"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings
from app.models.master import User
from app.services.rag_service import (
    GeminiEmbeddingDriver,
    index_knowledge_pdf_bytes,
    search_knowledge_chunks,
)
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from tests.pg_test_utils import (
    assert_safe_test_db_url,
    ensure_test_database_ready,
    resolve_test_pg_url,
    truncate_and_reseed,
)


@dataclass(frozen=True)
class SampleDocEntry:
    filename: str
    title: str
    category: str


@dataclass(frozen=True)
class EvalQuery:
    kind: str  # "IN_DOMAIN" | "OUT_OF_DOMAIN"
    question: str
    expected_targets: tuple[tuple[str, int], ...] = ()


SAMPLE_DOCS: tuple[SampleDocEntry, ...] = (
    SampleDocEntry("01_해외영업_업무규정.pdf", "해외영업 업무규정", "SALES_POLICY"),
    SampleDocEntry("02_견적서_작성_지침.pdf", "견적서 작성 지침", "QUOTATION_GUIDE"),
    SampleDocEntry("03_품목_카탈로그.pdf", "선박 부품 품목 카탈로그", "PRODUCT_CATALOG"),
    SampleDocEntry("04_거래처_관리지침.pdf", "해외 거래처 관리지침", "CUSTOMER_GUIDE"),
    SampleDocEntry("05_무역업무_매뉴얼.pdf", "선박 부품 무역업무 매뉴얼", "TRADE_MANUAL"),
)

EVAL_QUERIES: tuple[EvalQuery, ...] = (
    # 8 In-domain queries covering all 5 internal documents
    EvalQuery(
        kind="IN_DOMAIN",
        question="신규 해외 거래처의 기본 결제 조건과 예외 외상 거래 승인 절차는 어떻게 되나요?",
        expected_targets=(
            ("01_해외영업_업무규정.pdf", 3),
            ("04_거래처_관리지침.pdf", 2),
        ),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="견적서 최저 매출총이익률 기준과 마진 15% 미만 예외 승인 권한자는 누구인가요?",
        expected_targets=(("02_견적서_작성_지침.pdf", 1),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="CIF 인코텀즈 조건에서 해상 운임과 보험료 부대비용은 어떻게 처리해야 하나요?",
        expected_targets=(("02_견적서_작성_지침.pdf", 2),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question=(
            "MP-900 압력 센서의 제조사, HS 코드, 4-20mA IP67 사양 및 단가 미등록 시 처리 방법은?"
        ),
        expected_targets=(("03_품목_카탈로그.pdf", 3),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="HP-200 유압 펌프의 수출 HS 코드와 원산지, 제조사는 무엇인가요?",
        expected_targets=(("03_품목_카탈로그.pdf", 1),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="가용 재고가 고객 요청 수량보다 부족할 때 부분 출고가 가능한가요?",
        expected_targets=(("01_해외영업_업무규정.pdf", 2),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="수주 확정(ORDERED) 후 ERP 등록 발주서(PO)가 있는 거래 건의 취소 권한은 누구에게 있나요?",
        expected_targets=(("01_해외영업_업무규정.pdf", 3),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="상업송장(Commercial Invoice) 발행 필수 요건과 발행 후 상태 전이를 알려주세요.",
        expected_targets=(("05_무역업무_매뉴얼.pdf", 3),),
    ),
    # 5 Out-of-domain queries (must fall below recommended threshold)
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="우주선 부품 수출 규정과 NASA 항공우주 품질 인증 절차를 알려줘.",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="구내식당 오늘 점심 메뉴와 식권 충전 방법이 궁금해.",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="비트코인 결제 환전 절차와 암호화폐 법인세 신고 방법은?",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="직원 연차 휴가 신청 방법과 경조사 유급 휴가 일수는 몇 일인가요?",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="스마트폰 배터리 교체 수리 비용과 가까운 서비스센터 위치를 알려줘.",
    ),
)


def _resolve_api_key() -> str:
    key = (
        os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("TRADEFLOW_GEMINI_API_KEY", "").strip()
    )
    if not key:
        raise SystemExit(
            "ERROR: GEMINI_API_KEY (or TRADEFLOW_GEMINI_API_KEY) environment variable is required."
        )
    return key


def main() -> None:
    api_key = _resolve_api_key()
    test_db_url = assert_safe_test_db_url(resolve_test_pg_url())
    ensure_test_database_ready(test_db_url)

    engine = create_engine(test_db_url, pool_pre_ping=True, future=True)
    SessionTesting = sessionmaker(
        bind=engine,
        class_=Session,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    try:
        truncate_and_reseed(SessionTesting, db_url=test_db_url)

        with tempfile.TemporaryDirectory(prefix="tradeflow_rag_tune_") as tmp_dir:
            tune_settings = Settings(
                TRADEFLOW_DB_URL=test_db_url,
                GEMINI_API_KEY=api_key,
                STORAGE_DIR=tmp_dir,
            )
            driver = GeminiEmbeddingDriver(api_key=api_key)

            with SessionTesting() as db:
                manager = db.execute(
                    select(User).where(User.email == "manager@tradeflow.local")
                ).scalar_one()

                total_chunks = 0
                for entry in SAMPLE_DOCS:
                    pdf_path = KNOWLEDGE_DIR / entry.filename
                    if not pdf_path.is_file():
                        raise SystemExit(
                            f"ERROR: Missing sample knowledge PDF: {pdf_path}. "
                            "Run scripts/generate_sample_knowledge_pdfs.py first."
                        )
                    doc = index_knowledge_pdf_bytes(
                        db,
                        content=pdf_path.read_bytes(),
                        original_filename=entry.filename,
                        title=entry.title,
                        category=entry.category,
                        uploaded_by=manager,
                        embedding_driver=driver,
                        settings=tune_settings,
                    )
                    total_chunks += doc.chunk_count

                print(
                    f"Indexed {len(SAMPLE_DOCS)} PDFs ({total_chunks} chunks) using "
                    f"`{tune_settings.gemini_embedding_model}` "
                    f"({tune_settings.gemini_embedding_dim}d) into `tradeflow_test`.\n"
                )

                in_domain_scores: list[float] = []
                out_domain_scores: list[float] = []
                in_domain_hits = 0

                print(
                    "| Type | Query | Top Similarity | Retrieved (Doc / Page) | Expected | Hit |"
                )
                print("|---|---|---:|---|---|---|")

                for item in EVAL_QUERIES:
                    res = search_knowledge_chunks(
                        db,
                        query=item.question,
                        top_k=5,
                        threshold_override=0.0,
                        embedding_driver=driver,
                        settings=tune_settings,
                    )
                    top_sim = res.top_similarity if res.top_similarity is not None else 0.0
                    top_cit = res.citations[0] if res.citations else None
                    retrieved_label = (
                        f"{top_cit.document_name} p.{top_cit.page_number}"
                        if top_cit is not None
                        else "NONE"
                    )

                    if item.kind == "IN_DOMAIN":
                        in_domain_scores.append(top_sim)
                        expected_label = ", ".join(
                            f"{doc_name} p.{pg}" for doc_name, pg in item.expected_targets
                        )
                        is_hit = (
                            top_cit is not None
                            and (top_cit.document_name, top_cit.page_number)
                            in item.expected_targets
                        )
                        if is_hit:
                            in_domain_hits += 1
                        hit_str = "YES" if is_hit else "NO"
                    else:
                        out_domain_scores.append(top_sim)
                        expected_label = "(out-of-domain)"
                        hit_str = "N/A"

                    print(
                        f"| {item.kind} | {item.question} | {top_sim:.4f} | "
                        f"{retrieved_label} | {expected_label} | {hit_str} |"
                    )

                min_in = min(in_domain_scores)
                max_out = max(out_domain_scores)
                margin = min_in - max_out
                recommended = round((min_in + max_out) / 2.0, 2)

                print("\n### Threshold Tuning Summary")
                print(
                    f"- In-domain Top-1 Accuracy: {in_domain_hits}/{len(in_domain_scores)}"
                )
                print(f"- `min_in_domain`: `{min_in:.4f}`")
                print(f"- `max_out_of_domain`: `{max_out:.4f}`")
                print(f"- `separation_margin`: `{margin:.4f}`")
                print(f"- Recommended `rag_similarity_threshold`: `{recommended:.2f}`")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
