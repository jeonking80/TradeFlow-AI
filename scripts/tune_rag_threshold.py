#!/usr/bin/env python3
"""Reproducible RAG similarity threshold tuning & held-out benchmark against `tradeflow_test`.

Indexes all 5 sample internal knowledge PDFs from `sample_data/knowledge/` using real
`gemini-embedding-2` (768d) into the isolated `tradeflow_test` PostgreSQL database
(enforced via `assert_safe_test_db_url`), then evaluates TWO disjoint query sets:

1. Tuning / Dev Set (8 in-domain + 5 out-of-domain):
   Used to choose candidate threshold `T = round((min_in_domain + max_out_of_domain) / 2, 2)`.
2. Held-Out Evaluation Set (22 paraphrased in-domain across all 5 PDFs + 10 tricky
   out-of-domain queries, including maritime/export-adjacent topics):
   Used to verify generalization and check whether `min_in_domain - T >= 0.05` AND
   `T - max_out_of_domain >= 0.05` (`separation_gap >= 0.10`).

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

TARGET_SIDE_MARGIN = 0.05
TARGET_SEPARATION_GAP = 0.10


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


@dataclass(frozen=True)
class SplitMetrics:
    name: str
    in_total: int
    in_top1_hits: int
    in_pass_count: int
    out_total: int
    out_reject_count: int
    min_in_domain: float
    max_out_of_domain: float
    threshold: float

    @property
    def margin_above_threshold(self) -> float:
        return self.min_in_domain - self.threshold

    @property
    def margin_below_threshold(self) -> float:
        return self.threshold - self.max_out_of_domain

    @property
    def separation_gap(self) -> float:
        return self.min_in_domain - self.max_out_of_domain


SAMPLE_DOCS: tuple[SampleDocEntry, ...] = (
    SampleDocEntry("01_해외영업_업무규정.pdf", "해외영업 업무규정", "SALES_POLICY"),
    SampleDocEntry("02_견적서_작성_지침.pdf", "견적서 작성 지침", "QUOTATION_GUIDE"),
    SampleDocEntry("03_품목_카탈로그.pdf", "선박 부품 품목 카탈로그", "PRODUCT_CATALOG"),
    SampleDocEntry("04_거래처_관리지침.pdf", "해외 거래처 관리지침", "CUSTOMER_GUIDE"),
    SampleDocEntry("05_무역업무_매뉴얼.pdf", "선박 부품 무역업무 매뉴얼", "TRADE_MANUAL"),
)

# ---------------------------------------------------------------------------
# 1. Tuning / Dev Set (8 In-Domain + 5 Out-of-Domain) — Picks Threshold T
# ---------------------------------------------------------------------------

DEV_QUERIES: tuple[EvalQuery, ...] = (
    # 8 In-domain dev queries covering all 5 PDFs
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
    # 5 Out-of-domain dev queries (disjoint from Held-Out Eval OOD)
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="사내 카페 아메리카노 임직원 할인 쿠폰 사용 방법을 알려주세요.",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="사무실 복합기 토너 교체 신청과 프린터 고장 수리 요청 절차는?",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="사내 동호회 활동비 지원 기준과 분기별 영수증 정산 방법을 알려주세요.",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="주말 사옥 지하주차장 무료 개방 시간과 외부 방문 차량 등록 방법은?",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="임직원 종합 건강검진 지정 병원 예약 및 배우자 추가 지원금은 얼마인가요?",
    ),
)

# ---------------------------------------------------------------------------
# 2. Held-Out Evaluation Set (22 Paraphrased In-Domain + 10 Tricky OOD)
# ---------------------------------------------------------------------------

HELD_OUT_EVAL_QUERIES: tuple[EvalQuery, ...] = (
    # --- 01_해외영업_업무규정.pdf (5 queries) ---
    EvalQuery(
        kind="IN_DOMAIN",
        question="해외 견적서와 송장에 적용하는 기준 통화와 소수점 금액 반올림 방식은 무엇인가요?",
        expected_targets=(("01_해외영업_업무규정.pdf", 1),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="전 품목 재고가 충분할 때 RFQ 거래 건은 RECEIVED에서 어떤 상태로 바로 단축 전이하나요?",
        expected_targets=(("01_해외영업_업무규정.pdf", 1),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="조달 품목에 대해 공급업체 2곳 이상에서 회신이 오면 비교표는 어떤 기준으로 정렬되나요?",
        expected_targets=(("01_해외영업_업무규정.pdf", 2),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="AI 에이전트가 자동으로 실행할 수 없고 반드시 사람만 처리해야 하는 Human-Only 업무는?",
        expected_targets=(("01_해외영업_업무규정.pdf", 2),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="상업송장 발행 완료(INVOICED)나 취소(CANCELLED)로 종결된 거래 건을 나중에 수정할 수 있나요?",
        expected_targets=(("01_해외영업_업무규정.pdf", 3),),
    ),
    # --- 02_견적서_작성_지침.pdf (4 queries) ---
    EvalQuery(
        kind="IN_DOMAIN",
        question="영문 견적서 판매 단가는 확정 매입 원가에 몇 퍼센트 표준 마크업을 가산해 계산하나요?",
        expected_targets=(("02_견적서_작성_지침.pdf", 1),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="FOB Busan 조건 견적서에서는 해외 운임·보험료 부대비용을 얼마로 처리하나요?",
        expected_targets=(("02_견적서_작성_지침.pdf", 2),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="고객 영문 견적서의 기본 유효기간과 외부 조달 품목의 납기 검수·선적 버퍼 일수는 며칠인가요?",
        expected_targets=(("02_견적서_작성_지침.pdf", 3),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="반려되거나 조건이 바뀐 견적서를 개정할 때 기존 버전은 어떻게 보존되고 상태가 변하나요?",
        expected_targets=(("02_견적서_작성_지침.pdf", 3),),
    ),
    # --- 03_품목_카탈로그.pdf (4 queries) ---
    EvalQuery(
        kind="IN_DOMAIN",
        question="HP-200A-KIT 유압 펌프 정비 키트의 수출 HS 코드, 제조사, 등록 공급업체 납기일은?",
        expected_targets=(("03_품목_카탈로그.pdf", 1),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="고객 요청서에 HP-200A처럼 유사 품번이 기재되어 있으면 임의로 매칭해도 되나요?",
        expected_targets=(("03_품목_카탈로그.pdf", 1),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="선박용 150mm 볼 밸브 BV-150의 규격, 제조사, 원산지 및 HS 코드를 알려주세요.",
        expected_targets=(("03_품목_카탈로그.pdf", 2),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="선미관 축 씰 가스켓 SG-300의 제조사, HS 코드, 기본 공급업체 표준 납기일은 몇 일인가요?",
        expected_targets=(("03_품목_카탈로그.pdf", 2),),
    ),
    # --- 04_거래처_관리지침.pdf (5 queries) ---
    EvalQuery(
        kind="IN_DOMAIN",
        question="영업 담당자나 AI Agent가 신규 해외 고객사를 바로 활성(ACTIVE) 상태로 등록할 수 있나요?",
        expected_targets=(("04_거래처_관리지침.pdf", 1),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="부서장이 신규 거래처를 초안(DRAFT)에서 활성(ACTIVE)으로 승인하기 전에 무엇을 검토하나요?",
        expected_targets=(("04_거래처_관리지침.pdf", 1),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="기존 우수 거래처로 전환된 해외 고객사에 T/T 30 days 결제 조건을 적용할 수 있는 기준은?",
        expected_targets=(("04_거래처_관리지침.pdf", 2),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="24개월 이상 거래 실적이 없거나 대금 연체가 발생한 고객사는 물리 삭제하나요, 비활성화하나요?",
        expected_targets=(("04_거래처_관리지침.pdf", 3),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="신규 거래처 초안 등록 전에 동일 법인 중복 등록을 막기 위해 어떤 절차를 선행해야 하나요?",
        expected_targets=(("04_거래처_관리지침.pdf", 3),),
    ),
    # --- 05_무역업무_매뉴얼.pdf (4 queries) ---
    EvalQuery(
        kind="IN_DOMAIN",
        question="선박 부품 수출 서류에 누락 없이 기재해야 하는 필수 항목과 한국발 기본 선적항 표기는?",
        expected_targets=(("05_무역업무_매뉴얼.pdf", 1),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="공급업체 회신서의 원산지가 품목 마스터 기준 원산지와 다를 때 어떤 확인 절차를 거치나요?",
        expected_targets=(
            ("05_무역업무_매뉴얼.pdf", 2),
            ("03_품목_카탈로그.pdf", 2),
        ),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="수주 확정 거래 건에서 발주서(PO)를 발행할 때 재고 출고(INVENTORY) 품목도 포함되나요?",
        expected_targets=(("05_무역업무_매뉴얼.pdf", 2),),
    ),
    EvalQuery(
        kind="IN_DOMAIN",
        question="ERP 발주 등록 장애로 재시도할 때 중복 발주를 막기 위해 멱등키(Idempotency-Key)는 어떻게 쓰나요?",
        expected_targets=(("05_무역업무_매뉴얼.pdf", 2),),
    ),
    # --- 10 Tricky Held-Out Out-of-Domain Queries ---
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="우주선 부품 수출 규정",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="항공기 엔진 수입 관세",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="자동차 타이어 국내 배송비",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="구내식당 점심 메뉴",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="비트코인 법인세",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="직원 연차 휴가",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="스마트폰 수리비",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="부동산 임대차 계약",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="의료기기 FDA 허가",
    ),
    EvalQuery(
        kind="OUT_OF_DOMAIN",
        question="선원 승선 비자 발급",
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


def _evaluate_split(
    db: Session,
    *,
    split_name: str,
    queries: tuple[EvalQuery, ...],
    driver: GeminiEmbeddingDriver,
    settings: Settings,
    threshold: float | None = None,
) -> SplitMetrics:
    """Run all queries in a split, print a markdown table, and compute separation metrics."""
    rows: list[tuple[EvalQuery, float, str, str, bool | None]] = []
    in_scores: list[float] = []
    out_scores: list[float] = []
    in_top1_hits = 0

    for item in queries:
        res = search_knowledge_chunks(
            db,
            query=item.question,
            top_k=5,
            threshold_override=0.0,
            embedding_driver=driver,
            settings=settings,
        )
        top_sim = res.top_similarity if res.top_similarity is not None else 0.0
        top_cit = res.citations[0] if res.citations else None
        retrieved_label = (
            f"{top_cit.document_name} p.{top_cit.page_number}#c{top_cit.chunk_index}"
            if top_cit is not None
            else "NONE"
        )

        if item.kind == "IN_DOMAIN":
            in_scores.append(top_sim)
            expected_label = ", ".join(
                f"{doc_name} p.{pg}" for doc_name, pg in item.expected_targets
            )
            is_hit = (
                top_cit is not None
                and (top_cit.document_name, top_cit.page_number) in item.expected_targets
            )
            if is_hit:
                in_top1_hits += 1
            rows.append((item, top_sim, retrieved_label, expected_label, is_hit))
        else:
            out_scores.append(top_sim)
            rows.append((item, top_sim, retrieved_label, "(out-of-domain)", None))

    min_in = min(in_scores)
    max_out = max(out_scores)
    effective_threshold = (
        round((min_in + max_out) / 2.0, 2) if threshold is None else round(threshold, 2)
    )

    in_pass_count = sum(1 for s in in_scores if s >= effective_threshold)
    out_reject_count = sum(1 for s in out_scores if s < effective_threshold)

    print(f"\n## {split_name} (threshold T = {effective_threshold:.2f})")
    print(
        "| Type | Query | Top Sim | Pass/Reject | Retrieved (Doc / Page#Chunk) | Expected | Top-1 Hit |"
    )
    print("|---|---|---:|---|---|---|---|")
    for item, top_sim, retrieved_label, expected_label, is_hit in rows:
        if item.kind == "IN_DOMAIN":
            gate = "PASS" if top_sim >= effective_threshold else "MISS (<T)"
            hit_str = "YES" if is_hit else "NO"
        else:
            gate = "REJECT" if top_sim < effective_threshold else "FP (>=T)"
            hit_str = "N/A"
        print(
            f"| {item.kind} | {item.question} | {top_sim:.4f} | {gate} | "
            f"{retrieved_label} | {expected_label} | {hit_str} |"
        )

    metrics = SplitMetrics(
        name=split_name,
        in_total=len(in_scores),
        in_top1_hits=in_top1_hits,
        in_pass_count=in_pass_count,
        out_total=len(out_scores),
        out_reject_count=out_reject_count,
        min_in_domain=min_in,
        max_out_of_domain=max_out,
        threshold=effective_threshold,
    )

    print(f"\n### {split_name} Summary")
    print(
        f"- In-domain Top-1 Recall: `{metrics.in_top1_hits}/{metrics.in_total}` "
        f"({100.0 * metrics.in_top1_hits / metrics.in_total:.1f}%)"
    )
    print(
        f"- In-domain Pass Rate (`>= T`): `{metrics.in_pass_count}/{metrics.in_total}` "
        f"({100.0 * metrics.in_pass_count / metrics.in_total:.1f}%)"
    )
    print(
        f"- Out-of-domain Rejection Rate (`< T`): "
        f"`{metrics.out_reject_count}/{metrics.out_total}` "
        f"({100.0 * metrics.out_reject_count / metrics.out_total:.1f}%)"
    )
    print(f"- `min_in_domain`: `{metrics.min_in_domain:.4f}`")
    print(f"- `max_out_of_domain`: `{metrics.max_out_of_domain:.4f}`")
    print(f"- `margin_above_threshold` (`min_in - T`): `{metrics.margin_above_threshold:.4f}`")
    print(f"- `margin_below_threshold` (`T - max_out`): `{metrics.margin_below_threshold:.4f}`")
    print(f"- `separation_gap` (`min_in - max_out`): `{metrics.separation_gap:.4f}`")
    return metrics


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
                    f"Indexed {len(SAMPLE_DOCS)} PDFs ({total_chunks} clause/section chunks) "
                    f"using `{tune_settings.gemini_embedding_model}` "
                    f"({tune_settings.gemini_embedding_dim}d) into `tradeflow_test`."
                )

                dev_metrics = _evaluate_split(
                    db,
                    split_name="Tuning / Dev Set",
                    queries=DEV_QUERIES,
                    driver=driver,
                    settings=tune_settings,
                    threshold=None,
                )
                candidate_t = dev_metrics.threshold

                eval_metrics = _evaluate_split(
                    db,
                    split_name="Held-Out Evaluation Set",
                    queries=HELD_OUT_EVAL_QUERIES,
                    driver=driver,
                    settings=tune_settings,
                    threshold=candidate_t,
                )

                passes_above = eval_metrics.margin_above_threshold >= TARGET_SIDE_MARGIN
                passes_below = eval_metrics.margin_below_threshold >= TARGET_SIDE_MARGIN
                passes_gap = eval_metrics.separation_gap >= TARGET_SEPARATION_GAP
                verdict = "PASS" if (passes_above and passes_below and passes_gap) else "WARNING"

                print("\n## Overall Benchmark Verdict")
                print(f"- Candidate threshold `T` (from Dev midpoint): `{candidate_t:.2f}`")
                print(
                    f"- Held-Out `min_in_domain - T >= {TARGET_SIDE_MARGIN:.2f}`: "
                    f"`{eval_metrics.margin_above_threshold:.4f}` "
                    f"({'OK' if passes_above else 'BELOW TARGET'})"
                )
                print(
                    f"- Held-Out `T - max_out_of_domain >= {TARGET_SIDE_MARGIN:.2f}`: "
                    f"`{eval_metrics.margin_below_threshold:.4f}` "
                    f"({'OK' if passes_below else 'BELOW TARGET'})"
                )
                print(
                    f"- Held-Out `separation_gap >= {TARGET_SEPARATION_GAP:.2f}`: "
                    f"`{eval_metrics.separation_gap:.4f}` "
                    f"({'OK' if passes_gap else 'BELOW TARGET'})"
                )
                print(f"- Verdict: **{verdict}**")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
