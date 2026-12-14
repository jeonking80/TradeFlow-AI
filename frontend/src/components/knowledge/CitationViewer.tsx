"use client";

import { useEffect, useState } from "react";
import {
  BookOpenCheck,
  ChevronDown,
  ChevronUp,
  FileText,
  Quote,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";

import type { KnowledgeCitation, KnowledgeQueryResponse } from "@/lib/types";
import {
  formatSimilarityScore,
  getKnowledgeCategoryBadgeClass,
  getKnowledgeCategoryLabel,
} from "./constants";

interface CitationViewerProps {
  result: KnowledgeQueryResponse;
}

function getCitationKey(citation: KnowledgeCitation, index: number): string {
  return `${citation.knowledge_doc_id}-${citation.page_number}-${citation.chunk_index}-${index}`;
}

export function CitationViewer({ result }: CitationViewerProps) {
  const [expandedKeys, setExpandedKeys] = useState<Set<string>>(new Set());

  // Reset expanded citations when switching to a new query result
  useEffect(() => {
    setExpandedKeys(new Set());
  }, [result]);

  function toggleCitation(key: string) {
    setExpandedKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });
  }

  function toggleAllCitations() {
    if (expandedKeys.size === result.citations.length) {
      setExpandedKeys(new Set());
    } else {
      setExpandedKeys(
        new Set(result.citations.map((c, idx) => getCitationKey(c, idx))),
      );
    }
  }

  const thresholdText = formatSimilarityScore(result.applied_threshold);
  const topSimilarityText = formatSimilarityScore(result.top_similarity);
  const closestDocumentLabel =
    result.closest_document_title?.trim() ||
    result.closest_document_name?.trim() ||
    null;

  // Refusal / Hallucination-Blocking Card
  if (!result.has_sufficient_evidence) {
    return (
      <div className="rounded-xl border border-amber-200 bg-gradient-to-br from-slate-50 via-amber-50/40 to-slate-50 p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-amber-200 bg-amber-100/80 text-amber-700">
              <ShieldAlert className="h-5 w-5" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-sm font-bold text-slate-900">
                  등록된 사내 문서에서 관련 근거를 찾을 수 없습니다 (환각 방지 정책 적용)
                </h3>
              </div>
              <p className="mt-1 text-xs text-slate-500">
                질의: <span className="font-medium text-slate-700">{result.question}</span>
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="inline-flex items-center rounded-full border border-slate-200 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
              유사도 기준 {thresholdText}
            </span>
            {result.top_similarity !== null && (
              <span className="inline-flex items-center rounded-full border border-amber-200 bg-amber-100/70 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800">
                최고 유사도 점수 {topSimilarityText}
              </span>
            )}
          </div>
        </div>

        <div className="mt-4 rounded-lg border border-slate-200/80 bg-white/90 px-4 py-3 text-xs leading-relaxed text-slate-700">
          <p className="font-medium text-slate-800">
            {result.answer ||
              "등록된 사내 문서에서 해당 질문에 답할 수 있는 충분한 근거를 확인하지 못했습니다."}
          </p>
          {closestDocumentLabel && (
            <div className="mt-2.5 inline-flex max-w-full items-center gap-1.5 rounded-lg border border-amber-200/80 bg-amber-50/70 px-2.5 py-1.5 text-[11px] font-medium text-amber-900">
              <FileText className="h-3.5 w-3.5 shrink-0 text-amber-600" />
              <span className="break-words">
                참고: 가장 유사한 등록 문서는 「{closestDocumentLabel}」이나 기준
                유사도에 미달했습니다.
              </span>
            </div>
          )}
          <p className="mt-2 text-[11px] text-slate-500">
            사내 문서의 유사도 기준({thresholdText})을 충족하는 근거가 없는 경우,
            추측성 답변을 생성하지 않도록 환각 방지 정책이 적용됩니다. 검색 키워드를
            구체화하거나 문서 분류 필터를 &ldquo;전체&rdquo;로 변경해 다시 질의해 보세요.
          </p>
        </div>
      </div>
    );
  }

  // Grounded Answer + Interactive Citations Card
  const allExpanded =
    result.citations.length > 0 &&
    expandedKeys.size === result.citations.length;

  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
      {/* Grounded Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-emerald-50/50 px-5 py-3.5">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-emerald-600" />
          <span className="text-xs font-bold text-emerald-900">
            근거 기반 답변
          </span>
          <span className="inline-flex items-center rounded-full border border-emerald-200 bg-white px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
            유사도 기준 {thresholdText} 이상 충족
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {result.top_similarity !== null && (
            <span className="inline-flex items-center rounded-full border border-sky-200 bg-sky-50 px-2.5 py-0.5 text-[11px] font-medium text-sky-700">
              최고 유사도 점수 {topSimilarityText}
            </span>
          )}
          <span className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
            <BookOpenCheck className="h-3 w-3 text-slate-400" />
            근거 문서 인용 {result.citations.length}건
          </span>
        </div>
      </div>

      {/* Question & Answer Body */}
      <div className="px-5 py-4">
        <div className="mb-3 rounded-lg bg-slate-50 px-3.5 py-2 text-xs text-slate-600">
          <span className="font-semibold text-slate-500">질문:</span>{" "}
          <span className="font-medium text-slate-800">{result.question}</span>
        </div>

        <div className="whitespace-pre-wrap text-sm leading-relaxed text-slate-800">
          {result.answer}
        </div>
      </div>

      {/* Interactive Citations Section */}
      {result.citations.length > 0 && (
        <div className="border-t border-slate-100 bg-slate-50/60 px-5 py-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <Quote className="h-3.5 w-3.5 text-sky-600" />
              <h4 className="text-xs font-bold text-slate-800">
                참조 출처 인용 ({result.citations.length}건)
              </h4>
              <span className="text-[11px] text-slate-400">
                카드를 클릭하면 원문 발췌를 확인할 수 있습니다
              </span>
            </div>
            {result.citations.length > 1 && (
              <button
                type="button"
                onClick={toggleAllCitations}
                className="text-[11px] font-semibold text-sky-700 transition hover:text-sky-900"
              >
                {allExpanded ? "원문 모두 접기" : "원문 모두 펼치기"}
              </button>
            )}
          </div>

          <ul className="space-y-2">
            {result.citations.map((citation, index) => {
              const key = getCitationKey(citation, index);
              const isExpanded = expandedKeys.has(key);
              const categoryLabel = getKnowledgeCategoryLabel(citation.category);
              const categoryBadgeClass = getKnowledgeCategoryBadgeClass(
                citation.category,
              );
              const scoreText = formatSimilarityScore(citation.similarity_score);

              return (
                <li
                  key={key}
                  className="overflow-hidden rounded-lg border border-slate-200 bg-white transition hover:border-sky-300"
                >
                  <button
                    type="button"
                    onClick={() => toggleCitation(key)}
                    aria-expanded={isExpanded}
                    className="flex w-full items-center justify-between gap-3 px-3.5 py-2.5 text-left"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-sky-50 text-[10px] font-bold text-sky-700">
                        {index + 1}
                      </span>
                      <FileText className="h-4 w-4 shrink-0 text-sky-600" />
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="truncate text-xs font-semibold text-slate-900">
                            {citation.document_name} · {citation.page_number}페이지 · 유사도 {scoreText}
                          </span>
                          <span
                            className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[10px] font-semibold ${categoryBadgeClass}`}
                          >
                            {categoryLabel}
                          </span>
                        </div>
                        {citation.document_title &&
                          citation.document_title !== citation.document_name && (
                            <p className="mt-0.5 truncate text-[11px] text-slate-500">
                              {citation.document_title}
                            </p>
                          )}
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-1 text-[11px] font-medium text-slate-500">
                      <span className="hidden sm:inline">
                        {isExpanded ? "접기" : "원문 보기"}
                      </span>
                      {isExpanded ? (
                        <ChevronUp className="h-4 w-4 text-slate-400" />
                      ) : (
                        <ChevronDown className="h-4 w-4 text-slate-400" />
                      )}
                    </div>
                  </button>

                  {isExpanded && (
                    <div className="border-t border-slate-100 bg-slate-50/80 px-4 py-3">
                      <div className="mb-1.5 flex items-center justify-between text-[11px] font-medium text-slate-500">
                        <span>근거 원문 발췌 ({citation.page_number}페이지)</span>
                        <span>유사도 점수 {scoreText}</span>
                      </div>
                      <blockquote className="whitespace-pre-wrap rounded-lg border border-slate-200/80 bg-white px-3.5 py-2.5 text-xs leading-relaxed text-slate-700">
                        {citation.excerpt}
                      </blockquote>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
