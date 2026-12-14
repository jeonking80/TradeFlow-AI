"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  FileText,
  FolderOpen,
  History,
  Loader2,
  Lock,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";

import { CitationViewer } from "@/components/knowledge/CitationViewer";
import { KnowledgeUploadModal } from "@/components/knowledge/KnowledgeUploadModal";
import {
  INDEX_STATUS_META,
  KNOWLEDGE_CATEGORIES,
  formatKnowledgeError,
  formatKoreanDateTime,
  formatSimilarityScore,
  getKnowledgeCategoryBadgeClass,
  getKnowledgeCategoryLabel,
} from "@/components/knowledge/constants";
import { apiFetch } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type {
  KnowledgeCategory,
  KnowledgeDeleteResponse,
  KnowledgeDocumentItem,
  KnowledgeDocumentListResponse,
  KnowledgeQueryRequest,
  KnowledgeQueryResponse,
} from "@/lib/types";

type CategoryFilter = "ALL" | KnowledgeCategory;

interface DemoQuestionChip {
  question: string;
  isHallucinationDemo?: boolean;
}

const DEMO_QUESTION_CHIPS: DemoQuestionChip[] = [
  {
    question: "해외 신규 거래처의 결제 조건은 어떻게 설정해야 해?",
  },
  {
    question: "최저 매출총이익률 기준과 예외 승인 절차는?",
  },
  {
    question: "MP-900 품목의 제조사와 조달 절차는 어떻게 돼?",
  },
  {
    question: "우주선 부품 수출 규정 알려줘",
    isHallucinationDemo: true,
  },
];

interface SessionHistoryEntry {
  id: string;
  askedAt: string;
  categoryFilter: CategoryFilter;
  response: KnowledgeQueryResponse;
}

function getDocumentId(doc: KnowledgeDocumentItem): number {
  return doc.knowledge_doc_id ?? doc.id;
}

export default function KnowledgeSearchPage() {
  const { isManager } = useAuth();

  // Document Repository State (Left 4-col)
  const [docCategoryFilter, setDocCategoryFilter] =
    useState<CategoryFilter>("ALL");
  const [documents, setDocuments] = useState<KnowledgeDocumentItem[]>([]);
  const [totalDocs, setTotalDocs] = useState(0);
  const [docsLoading, setDocsLoading] = useState(true);
  const [docsError, setDocsError] = useState<string | null>(null);
  const [repoSuccessMsg, setRepoSuccessMsg] = useState<string | null>(null);

  // Upload Modal & Delete Confirmation State
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);

  // RAG Query Console State (Right 8-col)
  const [question, setQuestion] = useState("");
  const [queryCategory, setQueryCategory] = useState<CategoryFilter>("ALL");
  const [queryLoading, setQueryLoading] = useState(false);
  const [queryError, setQueryError] = useState<string | null>(null);
  const [currentResult, setCurrentResult] =
    useState<KnowledgeQueryResponse | null>(null);

  // Session Q&A History State
  const [history, setHistory] = useState<SessionHistoryEntry[]>([]);
  const [historySectionOpen, setHistorySectionOpen] = useState(true);
  const [expandedHistoryId, setExpandedHistoryId] = useState<string | null>(
    null,
  );

  const loadDocuments = useCallback(async (category: CategoryFilter) => {
    setDocsLoading(true);
    setDocsError(null);
    try {
      const params = new URLSearchParams();
      params.set("page", "1");
      params.set("page_size", "50");
      if (category !== "ALL") {
        params.set("category", category);
      }

      const data = await apiFetch<KnowledgeDocumentListResponse>(
        `/api/v1/knowledge/documents?${params.toString()}`,
      );
      setDocuments(Array.isArray(data.items) ? data.items : []);
      setTotalDocs(data.total ?? 0);
    } catch (err) {
      setDocsError(formatKnowledgeError(err, "list"));
    } finally {
      setDocsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDocuments(docCategoryFilter);
  }, [docCategoryFilter, loadDocuments]);

  function handleUploaded(createdDoc: KnowledgeDocumentItem) {
    setRepoSuccessMsg(
      `"${createdDoc.title}" 문서가 등록되었습니다 (${createdDoc.page_count ?? 0}페이지 · ${createdDoc.chunk_count}청크).`,
    );
    setDocsError(null);
    setConfirmDeleteId(null);

    if (
      docCategoryFilter !== "ALL" &&
      docCategoryFilter !== createdDoc.category
    ) {
      setDocCategoryFilter("ALL");
    } else {
      void loadDocuments(docCategoryFilter);
    }
  }

  async function handleConfirmDelete(doc: KnowledgeDocumentItem) {
    if (!isManager) return;
    const targetId = getDocumentId(doc);
    setDeletingId(targetId);
    setDocsError(null);
    setRepoSuccessMsg(null);
    try {
      await apiFetch<KnowledgeDeleteResponse>(
        `/api/v1/knowledge/documents/${targetId}`,
        {
          method: "DELETE",
        },
      );
      setConfirmDeleteId(null);
      setRepoSuccessMsg(`"${doc.title}" 문서와 관련 검색 인덱스가 삭제되었습니다.`);
      await loadDocuments(docCategoryFilter);
    } catch (err) {
      setDocsError(formatKnowledgeError(err, "delete"));
    } finally {
      setDeletingId(null);
    }
  }

  async function executeQuery(
    rawQuestion: string,
    selectedCategory: CategoryFilter,
  ) {
    const trimmed = rawQuestion.trim();
    if (!trimmed) {
      setQueryError("질문 내용을 입력해 주세요.");
      return;
    }

    setQueryLoading(true);
    setQueryError(null);
    try {
      const payload: KnowledgeQueryRequest = {
        question: trimmed,
      };
      if (selectedCategory !== "ALL") {
        payload.category = selectedCategory;
      }

      const res = await apiFetch<KnowledgeQueryResponse>(
        "/api/v1/knowledge/query",
        {
          method: "POST",
          body: payload,
        },
      );

      setCurrentResult(res);
      const entry: SessionHistoryEntry = {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        askedAt: new Date().toISOString(),
        categoryFilter: selectedCategory,
        response: res,
      };
      setHistory((prev) => [entry, ...prev].slice(0, 12));
    } catch (err) {
      setQueryError(formatKnowledgeError(err, "query"));
    } finally {
      setQueryLoading(false);
    }
  }

  function handleQuerySubmit(e: FormEvent) {
    e.preventDefault();
    void executeQuery(question, queryCategory);
  }

  function handleDemoChipClick(chipQuestion: string) {
    if (queryLoading) return;
    setQuestion(chipQuestion);
    void executeQuery(chipQuestion, queryCategory);
  }

  return (
    <>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left 4-col: Knowledge Document Repository */}
        <aside className="flex flex-col rounded-xl border border-slate-200 bg-white p-5 shadow-sm lg:col-span-4">
          {/* Repository Header */}
          <div className="flex items-start justify-between gap-2 border-b border-slate-100 pb-4">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-bold text-slate-900">
                  사내 문서 저장소
                </h2>
                <span className="inline-flex items-center rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600">
                  {totalDocs}건
                </span>
              </div>
              <p className="mt-0.5 text-[11px] text-slate-500">
                사내 규정 · 지침 · 품목 카탈로그 벡터 인덱스
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                onClick={() => void loadDocuments(docCategoryFilter)}
                disabled={docsLoading}
                title="문서 목록 새로고침"
                aria-label="문서 목록 새로고침"
                className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-500 transition hover:bg-slate-50 hover:text-slate-700 disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${docsLoading ? "animate-spin" : ""}`}
                />
              </button>
              <button
                type="button"
                disabled={!isManager}
                title={
                  isManager
                    ? "사내 지식 문서 PDF 업로드"
                    : "MANAGER 권한이 필요합니다"
                }
                onClick={() => {
                  if (isManager) {
                    setRepoSuccessMsg(null);
                    setUploadModalOpen(true);
                  }
                }}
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
          </div>

          {/* STAFF Role Notice */}
          {!isManager && (
            <div className="mt-3 flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
              <Lock className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              문서 업로드 및 삭제는 MANAGER 권한이 필요합니다.
            </div>
          )}

          {/* Category Filter Pills */}
          <div className="mt-3 flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() => {
                setConfirmDeleteId(null);
                setDocCategoryFilter("ALL");
              }}
              className={`rounded-full px-2.5 py-1 text-[11px] font-semibold transition ${
                docCategoryFilter === "ALL"
                  ? "bg-[#0f172a] text-white shadow-sm"
                  : "border border-slate-200 bg-slate-50 text-slate-600 hover:border-slate-300 hover:bg-slate-100"
              }`}
            >
              전체
            </button>
            {KNOWLEDGE_CATEGORIES.map((cat) => {
              const active = docCategoryFilter === cat.value;
              return (
                <button
                  key={cat.value}
                  type="button"
                  onClick={() => {
                    setConfirmDeleteId(null);
                    setDocCategoryFilter(cat.value);
                  }}
                  className={`rounded-full px-2.5 py-1 text-[11px] font-semibold transition ${
                    active
                      ? "bg-[#0f172a] text-white shadow-sm"
                      : "border border-slate-200 bg-slate-50 text-slate-600 hover:border-slate-300 hover:bg-slate-100"
                  }`}
                >
                  {cat.label}
                </button>
              );
            })}
          </div>

          {/* Repository Feedback Banners */}
          {repoSuccessMsg && (
            <div className="mt-3 flex items-start justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-xs text-emerald-800">
              <div className="flex items-start gap-2">
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
                <span>{repoSuccessMsg}</span>
              </div>
              <button
                type="button"
                onClick={() => setRepoSuccessMsg(null)}
                aria-label="알림 닫기"
                className="rounded p-0.5 text-emerald-600 hover:bg-emerald-100"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {docsError && (
            <div className="mt-3 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs text-rose-800">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-600" />
              <span>{docsError}</span>
            </div>
          )}

          {/* Document List Body */}
          <div className="mt-4 flex-1">
            {docsLoading ? (
              <div className="space-y-2.5">
                {[1, 2, 3].map((n) => (
                  <div
                    key={n}
                    className="animate-pulse rounded-lg border border-slate-200 bg-slate-50/70 p-3"
                  >
                    <div className="h-3.5 w-3/4 rounded bg-slate-200" />
                    <div className="mt-2 h-2.5 w-1/2 rounded bg-slate-200" />
                    <div className="mt-2.5 flex gap-2">
                      <div className="h-4 w-16 rounded-full bg-slate-200" />
                      <div className="h-4 w-16 rounded-full bg-slate-200" />
                    </div>
                  </div>
                ))}
              </div>
            ) : documents.length === 0 ? (
              <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-4 py-10 text-center">
                <FolderOpen className="h-7 w-7 text-slate-400" />
                <p className="mt-2.5 text-xs font-semibold text-slate-700">
                  {docCategoryFilter === "ALL"
                    ? "등록된 사내 지식 문서가 없습니다"
                    : "해당 분류에 등록된 문서가 없습니다"}
                </p>
                <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
                  {docCategoryFilter !== "ALL"
                    ? "다른 분류를 선택하거나 전체 목록을 확인해 보세요."
                    : isManager
                      ? "우측 상단의 '+ PDF 업로드' 버튼으로 사내 규정, 지침, 카탈로그 PDF를 등록해 주세요."
                      : "부서장(MANAGER) 권한으로 사내 규정 및 카탈로그 PDF를 등록하면 질의응답을 이용할 수 있습니다."}
                </p>
                {docCategoryFilter !== "ALL" ? (
                  <button
                    type="button"
                    onClick={() => setDocCategoryFilter("ALL")}
                    className="mt-3 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
                  >
                    전체 문서 보기
                  </button>
                ) : (
                  isManager && (
                    <button
                      type="button"
                      onClick={() => setUploadModalOpen(true)}
                      className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-slate-800"
                    >
                      <Upload className="h-3.5 w-3.5" />
                      첫 번째 PDF 업로드
                    </button>
                  )
                )}
              </div>
            ) : (
              <ul className="space-y-2.5">
                {documents.map((doc) => {
                  const docId = getDocumentId(doc);
                  const categoryLabel = getKnowledgeCategoryLabel(doc.category);
                  const categoryBadgeClass = getKnowledgeCategoryBadgeClass(
                    doc.category,
                  );
                  const statusMeta =
                    INDEX_STATUS_META[doc.index_status] ??
                    INDEX_STATUS_META.PENDING;
                  const isConfirming = confirmDeleteId === docId;
                  const isDeleting = deletingId === docId;

                  return (
                    <li
                      key={docId}
                      className="rounded-lg border border-slate-200 bg-slate-50/60 p-3 transition hover:border-slate-300 hover:bg-white"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex min-w-0 items-start gap-2.5">
                          <FileText className="mt-0.5 h-4 w-4 shrink-0 text-sky-600" />
                          <div className="min-w-0">
                            <p
                              className="truncate text-xs font-bold text-slate-900"
                              title={doc.title}
                            >
                              {doc.title}
                            </p>
                            <p
                              className="mt-0.5 truncate text-[11px] text-slate-500"
                              title={doc.original_filename}
                            >
                              {doc.original_filename}
                            </p>
                          </div>
                        </div>

                        <button
                          type="button"
                          disabled={!isManager || isDeleting}
                          title={
                            isManager
                              ? "문서 삭제"
                              : "MANAGER 권한이 필요합니다"
                          }
                          aria-label={
                            isManager
                              ? `${doc.title} 삭제`
                              : "MANAGER 권한이 필요합니다"
                          }
                          onClick={() => {
                            if (!isManager) return;
                            setConfirmDeleteId(isConfirming ? null : docId);
                          }}
                          className={`shrink-0 rounded-md p-1.5 transition ${
                            isManager
                              ? isConfirming
                                ? "bg-rose-50 text-rose-600"
                                : "text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                              : "cursor-not-allowed text-slate-300"
                          }`}
                        >
                          {isDeleting ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin text-rose-500" />
                          ) : (
                            <Trash2 className="h-3.5 w-3.5" />
                          )}
                        </button>
                      </div>

                      {/* Badges & Metadata Row */}
                      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                        <span
                          className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[10px] font-semibold ${categoryBadgeClass}`}
                        >
                          {categoryLabel}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${statusMeta.badgeClass}`}
                        >
                          <span
                            className={`h-1.5 w-1.5 rounded-full ${statusMeta.dotClass}`}
                          />
                          {statusMeta.label}
                        </span>
                        <span className="text-[11px] font-medium text-slate-500">
                          {doc.page_count ?? 0}페이지 · {doc.chunk_count}청크
                        </span>
                      </div>

                      {/* Indexing Failure Notice */}
                      {doc.index_status === "FAILED" && (
                        <p className="mt-2 rounded-md border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-[11px] text-rose-700">
                          인덱싱 처리 중 오류가 발생했습니다. 문서를 삭제한 뒤 다시 업로드해 주세요.
                        </p>
                      )}

                      {/* Inline Delete Confirmation (MANAGER only) */}
                      {isManager && isConfirming && (
                        <div className="mt-2.5 rounded-lg border border-rose-200 bg-rose-50/90 p-2.5">
                          <p className="text-[11px] font-medium text-rose-900">
                            이 문서와 벡터 검색 인덱스를 삭제하시겠습니까?
                          </p>
                          <div className="mt-2 flex items-center justify-end gap-1.5">
                            <button
                              type="button"
                              disabled={isDeleting}
                              onClick={() => setConfirmDeleteId(null)}
                              className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
                            >
                              취소
                            </button>
                            <button
                              type="button"
                              disabled={isDeleting}
                              onClick={() => void handleConfirmDelete(doc)}
                              className="inline-flex items-center gap-1 rounded-md bg-rose-600 px-2.5 py-1 text-[11px] font-semibold text-white transition hover:bg-rose-700 disabled:opacity-50"
                            >
                              {isDeleting && (
                                <Loader2 className="h-3 w-3 animate-spin" />
                              )}
                              삭제 확인
                            </button>
                          </div>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </aside>

        {/* Right 8-col: RAG Query Console */}
        <section className="flex flex-col gap-5 lg:col-span-8">
          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex items-center gap-2">
              <BookOpen className="h-5 w-5 text-sky-600" />
              <h2 className="text-sm font-bold text-slate-900">
                사내 규정 · 카탈로그 RAG 질의응답
              </h2>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-slate-500">
              등록된 사내 규정·지침·카탈로그를 벡터 검색하여 근거 기반 답변과
              문서명·페이지 출처를 제공합니다. 유사도 기준에 미달하는 질문은 환각
              방지 정책에 따라 답변을 차단합니다.
            </p>

            {/* Query Input Form */}
            <form
              onSubmit={handleQuerySubmit}
              className="mt-4 flex flex-col gap-2 sm:flex-row"
            >
              <select
                aria-label="검색 대상 분류"
                value={queryCategory}
                disabled={queryLoading}
                onChange={(e) =>
                  setQueryCategory(e.target.value as CategoryFilter)
                }
                className="rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-xs font-medium text-slate-700 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-100 sm:w-40"
              >
                <option value="ALL">전체 분류</option>
                {KNOWLEDGE_CATEGORIES.map((cat) => (
                  <option key={cat.value} value={cat.value}>
                    {cat.label}
                  </option>
                ))}
              </select>

              <div className="relative flex-1">
                <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-400" />
                <input
                  type="text"
                  value={question}
                  disabled={queryLoading}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder="사내 해외영업 규정, 마진 기준, 품목 카탈로그에 대해 질문하세요..."
                  className="w-full rounded-lg border border-slate-300 py-2.5 pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-100"
                />
              </div>

              <button
                type="submit"
                disabled={queryLoading || !question.trim()}
                className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2.5 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {queryLoading ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    검색 중...
                  </>
                ) : (
                  <>
                    <Search className="h-3.5 w-3.5" />
                    질의하기
                  </>
                )}
              </button>
            </form>

            {/* Quick Demo Question Chips */}
            <div className="mt-3">
              <p className="mb-1.5 text-[11px] font-semibold text-slate-500">
                빠른 질문 예시
              </p>
              <div className="flex flex-wrap gap-1.5">
                {DEMO_QUESTION_CHIPS.map((chip) => (
                  <button
                    key={chip.question}
                    type="button"
                    disabled={queryLoading}
                    onClick={() => handleDemoChipClick(chip.question)}
                    className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-medium transition disabled:cursor-not-allowed disabled:opacity-50 ${
                      chip.isHallucinationDemo
                        ? "border-amber-200 bg-amber-50/70 text-amber-900 hover:border-amber-300 hover:bg-amber-100/70"
                        : "border-slate-200 bg-slate-50 text-slate-700 hover:border-sky-300 hover:bg-sky-50 hover:text-sky-800"
                    }`}
                  >
                    {chip.isHallucinationDemo ? (
                      <ShieldAlert className="h-3 w-3 shrink-0 text-amber-600" />
                    ) : (
                      <Sparkles className="h-3 w-3 shrink-0 text-sky-500" />
                    )}
                    <span>{chip.question}</span>
                    {chip.isHallucinationDemo && (
                      <span className="rounded bg-amber-200/70 px-1 py-0.2 text-[10px] font-semibold text-amber-900">
                        환각 차단
                      </span>
                    )}
                  </button>
                ))}
              </div>
            </div>

            {/* Query Error Banner */}
            {queryError && (
              <div
                className="mt-4 flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800"
                role="alert"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                <span>{queryError}</span>
              </div>
            )}

            {/* Query Loading / Current Result / Empty State */}
            <div className="mt-5">
              {queryLoading ? (
                <div className="flex flex-col items-center justify-center rounded-xl border border-sky-100 bg-sky-50/50 px-6 py-12 text-center">
                  <Loader2 className="h-7 w-7 animate-spin text-sky-600" />
                  <p className="mt-3 text-xs font-bold text-slate-800">
                    사내 문서 벡터 검색 및 근거 검증 답변을 생성하고 있습니다...
                  </p>
                  <p className="mt-1 text-[11px] text-slate-500">
                    유사도 기준 충족 여부와 참조 페이지를 확인하는 중입니다.
                  </p>
                </div>
              ) : currentResult ? (
                <CitationViewer result={currentResult} />
              ) : (
                <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-6 py-12 text-center">
                  <BookOpen className="h-7 w-7 text-slate-400" />
                  <p className="mt-2.5 text-xs font-semibold text-slate-700">
                    근거 기반 답변 및 근거 문서 인용 뷰어
                  </p>
                  <p className="mt-1 max-w-md text-[11px] leading-relaxed text-slate-500">
                    위 입력창에 질문을 입력하거나 예시 질문 칩을 클릭하면 답변
                    본문과 함께 참조 문서명·페이지 번호·유사도 점수·원문 발췌가
                    표시됩니다.
                  </p>
                </div>
              )}
            </div>
          </div>

          {/* Collapsible Recent Session Q&A History */}
          {history.length > 0 && (
            <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="flex items-center justify-between gap-2 border-b border-slate-100 px-5 py-3.5">
                <button
                  type="button"
                  onClick={() => setHistorySectionOpen((prev) => !prev)}
                  className="flex items-center gap-2 text-left"
                >
                  <History className="h-4 w-4 text-slate-500" />
                  <h3 className="text-xs font-bold text-slate-900">
                    최근 질의 이력 ({history.length}건)
                  </h3>
                  <span className="text-[11px] text-slate-400">
                    근거 충족 답변과 환각 차단 결과를 비교할 수 있습니다
                  </span>
                  {historySectionOpen ? (
                    <ChevronUp className="h-4 w-4 text-slate-400" />
                  ) : (
                    <ChevronDown className="h-4 w-4 text-slate-400" />
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setHistory([]);
                    setExpandedHistoryId(null);
                  }}
                  className="text-[11px] font-medium text-slate-400 transition hover:text-slate-700"
                >
                  이력 지우기
                </button>
              </div>

              {historySectionOpen && (
                <ul className="divide-y divide-slate-100">
                  {history.map((entry) => {
                    const isExpanded = expandedHistoryId === entry.id;
                    const grounded = entry.response.has_sufficient_evidence;
                    const topScore = formatSimilarityScore(
                      entry.response.top_similarity,
                    );

                    return (
                      <li key={entry.id} className="bg-white">
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedHistoryId(isExpanded ? null : entry.id)
                          }
                          aria-expanded={isExpanded}
                          className="flex w-full items-center justify-between gap-3 px-5 py-3 text-left transition hover:bg-slate-50/80"
                        >
                          <div className="flex min-w-0 items-center gap-2.5">
                            {grounded ? (
                              <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
                                <ShieldCheck className="h-3 w-3" />
                                근거 충족
                              </span>
                            ) : (
                              <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-800">
                                <ShieldAlert className="h-3 w-3" />
                                근거 부족 · 차단
                              </span>
                            )}
                            <span className="truncate text-xs font-semibold text-slate-800">
                              {entry.response.question}
                            </span>
                          </div>

                          <div className="flex shrink-0 items-center gap-2 text-[11px] text-slate-500">
                            {entry.categoryFilter !== "ALL" && (
                              <span className="hidden rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600 sm:inline">
                                {getKnowledgeCategoryLabel(
                                  entry.categoryFilter,
                                )}
                              </span>
                            )}
                            <span className="hidden sm:inline">
                              유사도 {topScore}
                            </span>
                            <span className="inline-flex items-center gap-1 text-[10px] text-slate-400">
                              <Clock className="h-3 w-3" />
                              {formatKoreanDateTime(entry.askedAt)}
                            </span>
                            {isExpanded ? (
                              <ChevronUp className="h-4 w-4 text-slate-400" />
                            ) : (
                              <ChevronDown className="h-4 w-4 text-slate-400" />
                            )}
                          </div>
                        </button>

                        {isExpanded && (
                          <div className="border-t border-slate-100 bg-slate-50/50 px-5 py-4">
                            <CitationViewer result={entry.response} />
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          )}
        </section>
      </div>

      {/* MANAGER-only PDF Upload Modal */}
      <KnowledgeUploadModal
        isOpen={uploadModalOpen}
        onClose={() => setUploadModalOpen(false)}
        onUploaded={handleUploaded}
      />
    </>
  );
}
