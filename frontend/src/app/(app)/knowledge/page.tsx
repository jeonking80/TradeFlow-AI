"use client";

import { useState } from "react";
import {
  BookOpen,
  FileText,
  Lock,
  Search,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";

import { useAuth } from "@/lib/auth";

const SAMPLE_QUESTIONS = [
  "해외 신규 거래처의 결제 조건은 어떻게 설정해야 해?",
  "최저 매출총이익률 기준과 예외 승인 절차는?",
  "사내에 없는 질문 테스트: 우주선 부품 수출 규정",
];

const SEEDED_DOC_PLACEHOLDERS = [
  { name: "해외영업_업무규정.pdf", category: "SALES_POLICY" },
  { name: "견적서_작성_지침.pdf", category: "QUOTATION_GUIDE" },
  { name: "품목_카탈로그.pdf", category: "PRODUCT_CATALOG" },
  { name: "거래처_관리지침.pdf", category: "CUSTOMER_GUIDE" },
  { name: "무역업무_매뉴얼.pdf", category: "TRADE_MANUAL" },
];

export default function KnowledgeSearchPage() {
  const { isManager } = useAuth();
  const [question, setQuestion] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  function handleQueryPreview() {
    if (!question.trim()) return;
    setNotice(
      "RAG 질의응답 API(POST /api/v1/knowledge/query · pgvector 768d + 코사인 유사도 임계값 0.65 환각 차단)는 STEP 7에서 연결됩니다.",
    );
  }

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
      {/* Left 4col: Knowledge Document Registry */}
      <aside className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm lg:col-span-4">
        <div className="flex items-start justify-between gap-2 border-b border-slate-100 pb-4">
          <div>
            <h2 className="text-sm font-bold text-slate-900">사내 문서 저장소</h2>
            <p className="mt-0.5 text-[11px] text-slate-500">
              페이지 단위 청킹 · pgvector HNSW 인덱스
            </p>
          </div>
          <button
            type="button"
            disabled={!isManager}
            title={
              isManager
                ? "STEP 7에서 지식 문서 PDF 업로드가 활성화됩니다"
                : "MANAGER 권한이 필요합니다"
            }
            onClick={() =>
              setNotice(
                "지식 문서 업로드 API(POST /api/v1/knowledge/documents)는 STEP 7에서 연결됩니다.",
              )
            }
            className={`inline-flex shrink-0 items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              isManager
                ? "bg-[#0f172a] text-white hover:bg-slate-800"
                : "cursor-not-allowed border border-slate-200 bg-slate-100 text-slate-400"
            }`}
          >
            {isManager ? (
              <Upload className="h-3.5 w-3.5" />
            ) : (
              <Lock className="h-3.5 w-3.5" />
            )}
            + PDF 업로드
          </button>
        </div>

        {!isManager && (
          <div className="mt-3 flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
            <Lock className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            지식 문서 업로드 및 삭제는 MANAGER 권한이 필요합니다.
          </div>
        )}

        <ul className="mt-4 space-y-2">
          {SEEDED_DOC_PLACEHOLDERS.map((doc) => (
            <li
              key={doc.name}
              className="flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2.5"
            >
              <div className="flex min-w-0 items-center gap-2.5">
                <FileText className="h-4 w-4 shrink-0 text-sky-600" />
                <div className="min-w-0">
                  <div className="truncate text-xs font-semibold text-slate-800">
                    {doc.name}
                  </div>
                  <div className="font-mono text-[10px] text-slate-500">
                    {doc.category} · STEP 7 인덱싱 예정
                  </div>
                </div>
              </div>
              <button
                type="button"
                disabled={!isManager}
                title={
                  isManager
                    ? "STEP 7에서 삭제 API 연결 예정"
                    : "MANAGER 권한이 필요합니다"
                }
                className={`rounded p-1.5 transition ${
                  isManager
                    ? "text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                    : "cursor-not-allowed text-slate-300"
                }`}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </li>
          ))}
        </ul>
      </aside>

      {/* Right 8col: RAG Query Console */}
      <section className="flex flex-col rounded-xl border border-slate-200 bg-white p-6 shadow-sm lg:col-span-8">
        <div className="flex items-center gap-2">
          <BookOpen className="h-5 w-5 text-sky-600" />
          <h2 className="text-sm font-bold text-slate-900">
            사내 규정 · 카탈로그 RAG 질의응답
          </h2>
        </div>
        <p className="mt-1 text-xs text-slate-500">
          유사도 임계값(`rag_similarity_threshold = 0.65`) 미달 시 환각을 차단하고
          근거 부족 안내를 반환하며, 근거 충족 시 문서명과 페이지 번호를 인용합니다.
        </p>

        <div className="mt-4 flex gap-2">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <input
              type="text"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") handleQueryPreview();
              }}
              placeholder="사내 해외영업 규정, 마진 기준, 품목 카탈로그에 대해 질문하세요..."
              className="w-full rounded-lg border border-slate-300 py-2.5 pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20"
            />
          </div>
          <button
            type="button"
            onClick={handleQueryPreview}
            className="rounded-lg bg-[#0f172a] px-4 py-2.5 text-xs font-semibold text-white transition hover:bg-slate-800"
          >
            질의하기
          </button>
        </div>

        {/* Example Question Chips */}
        <div className="mt-3 flex flex-wrap gap-1.5">
          {SAMPLE_QUESTIONS.map((sample) => (
            <button
              key={sample}
              type="button"
              onClick={() => setQuestion(sample)}
              className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-[11px] text-slate-600 transition hover:border-sky-300 hover:bg-sky-50 hover:text-sky-700"
            >
              <Sparkles className="h-3 w-3 text-sky-500" />
              {sample}
            </button>
          ))}
        </div>

        {notice && (
          <div className="mt-4 rounded-lg border border-sky-200 bg-sky-50 px-4 py-3 text-xs text-sky-800">
            {notice}
          </div>
        )}

        <div className="mt-6 flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/70 p-10 text-center">
          <BookOpen className="h-7 w-7 text-slate-400" />
          <p className="mt-2.5 text-xs font-semibold text-slate-700">
            근거 기반 답변 및 페이지 출처 인용 뷰어
          </p>
          <p className="mt-1 max-w-md text-[11px] leading-relaxed text-slate-500">
            질의 실행 시 답변 본문과 함께 참조 문서명·페이지 번호·코사인 유사도
            점수·청크 원문 발췌가 하단 카드에 표시됩니다.
          </p>
        </div>
      </section>
    </div>
  );
}
