"use client";

import { useState } from "react";
import {
  AlertCircle,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Code2,
  PauseCircle,
  ShieldAlert,
  Terminal,
  XCircle,
} from "lucide-react";

import type { AgentToolCallSummary } from "@/lib/types";

export type ToolCategoryKey =
  | "EXTRACTION"
  | "READ_ONLY"
  | "ERP_DETERMINISTIC"
  | "DRAFT_ONLY"
  | "HUMAN_PAUSE"
  | "BLOCKED";

export interface ToolCategoryMeta {
  key: ToolCategoryKey;
  label: string;
  badgeClass: string;
}

export const TOOL_CATEGORY_META: Record<ToolCategoryKey, ToolCategoryMeta> = {
  EXTRACTION: {
    key: "EXTRACTION",
    label: "문서 추출",
    badgeClass: "border-violet-200 bg-violet-50 text-violet-800",
  },
  READ_ONLY: {
    key: "READ_ONLY",
    label: "조회 전용",
    badgeClass: "border-slate-200 bg-slate-100 text-slate-700",
  },
  ERP_DETERMINISTIC: {
    key: "ERP_DETERMINISTIC",
    label: "ERP · 정밀 계산",
    badgeClass: "border-indigo-200 bg-indigo-50 text-indigo-800",
  },
  DRAFT_ONLY: {
    key: "DRAFT_ONLY",
    label: "초안 생성",
    badgeClass: "border-sky-200 bg-sky-50 text-sky-800",
  },
  HUMAN_PAUSE: {
    key: "HUMAN_PAUSE",
    label: "담당자 확인",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
  },
  BLOCKED: {
    key: "BLOCKED",
    label: "보안 차단",
    badgeClass: "border-rose-300 bg-rose-100 text-rose-800",
  },
};

export interface AllowedToolDefinition {
  name: string;
  category: Exclude<ToolCategoryKey, "BLOCKED">;
  description: string;
}

export const ALLOWED_AGENT_TOOLS: AllowedToolDefinition[] = [
  {
    name: "analyze_document",
    category: "EXTRACTION",
    description: "업로드 문서 OCR 및 구조화 데이터 추출",
  },
  {
    name: "search_customer",
    category: "READ_ONLY",
    description: "해외 고객사 마스터 조회",
  },
  {
    name: "create_customer_draft",
    category: "DRAFT_ONLY",
    description: "신규 거래처 초안 생성 (최종 승인은 관리자 전용)",
  },
  {
    name: "search_product",
    category: "READ_ONLY",
    description: "품목 정확 일치 및 유사 품목 후보 검색",
  },
  {
    name: "check_inventory",
    category: "ERP_DETERMINISTIC",
    description: "ERP 실시간 가용재고 조회 및 조달 필요 여부 판정",
  },
  {
    name: "request_supplier_quote",
    category: "DRAFT_ONLY",
    description: "조달 필요 품목 공급업체 견적 요청서(SRFQ) 초안 생성",
  },
  {
    name: "compare_supplier_quotes",
    category: "ERP_DETERMINISTIC",
    description: "공급업체 총액·납기·원산지 자동 비교",
  },
  {
    name: "calculate_price",
    category: "ERP_DETERMINISTIC",
    description: "확정 원가 기반 마크업·마진율 정밀 계산",
  },
  {
    name: "create_quotation",
    category: "DRAFT_ONLY",
    description: "영문 견적서 초안 생성 (승인 대기 상태로 저장)",
  },
  {
    name: "search_knowledge",
    category: "READ_ONLY",
    description: "사내 규정·제품 카탈로그 지식 검색",
  },
  {
    name: "ask_user",
    category: "HUMAN_PAUSE",
    description: "담당자 확인 요청 생성 및 실행 일시정지",
  },
  {
    name: "draft_email",
    category: "DRAFT_ONLY",
    description: "영문 이메일 초안 생성 (자동 발송 없음)",
  },
];

const TOOL_CATEGORY_BY_NAME: Record<string, Exclude<ToolCategoryKey, "BLOCKED">> =
  Object.fromEntries(ALLOWED_AGENT_TOOLS.map((t) => [t.name, t.category]));

export function getToolCategoryMeta(
  toolName: string,
  status?: AgentToolCallSummary["status"],
): ToolCategoryMeta {
  if (status === "BLOCKED") {
    return TOOL_CATEGORY_META.BLOCKED;
  }
  const key = TOOL_CATEGORY_BY_NAME[toolName];
  if (key) {
    return TOOL_CATEGORY_META[key];
  }
  return TOOL_CATEGORY_META.READ_ONLY;
}

function formatJson(value: unknown): string {
  if (value === undefined || value === null) {
    return "{}";
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function formatTimeOnly(iso: string | undefined): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleTimeString("ko-KR", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

interface ToolCallTimelineProps {
  toolCalls: AgentToolCallSummary[];
  compact?: boolean;
  emptyMessage?: string;
}

export function ToolCallTimeline({
  toolCalls,
  compact = false,
  emptyMessage = "이 실행에서 호출된 도구가 없습니다.",
}: ToolCallTimelineProps) {
  const [expandedKeys, setExpandedKeys] = useState<Record<string, boolean>>({});

  if (!toolCalls || toolCalls.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-6 text-center text-xs text-slate-500">
        {emptyMessage}
      </div>
    );
  }

  const ordered = [...toolCalls].sort((a, b) => a.step_no - b.step_no);
  const blockedCount = ordered.filter((tc) => tc.status === "BLOCKED").length;

  const allKeys = ordered.map((tc, idx) =>
    String(tc.id ?? `step-${tc.step_no}-${idx}`),
  );
  const allExpanded =
    allKeys.length > 0 && allKeys.every((key) => Boolean(expandedKeys[key]));

  function toggleStep(key: string) {
    setExpandedKeys((prev) => ({ ...prev, [key]: !prev[key] }));
  }

  function handleToggleAll() {
    if (allExpanded) {
      setExpandedKeys({});
    } else {
      const next: Record<string, boolean> = {};
      for (const k of allKeys) {
        next[k] = true;
      }
      setExpandedKeys(next);
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs font-bold text-slate-800">
          <span className="inline-flex items-center gap-1.5">
            <Terminal className="h-3.5 w-3.5 text-sky-600" />
            <span>도구 호출 타임라인 ({ordered.length}단계)</span>
          </span>
          {blockedCount > 0 && (
            <span className="inline-flex items-center gap-1 rounded-full border border-rose-300 bg-rose-50 px-2 py-0.5 text-[10px] font-semibold text-rose-800">
              <ShieldAlert className="h-3 w-3 text-rose-600" />
              차단된 도구 호출 {blockedCount}건
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={handleToggleAll}
          className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 transition hover:bg-slate-50 hover:text-slate-900"
        >
          <Code2 className="h-3 w-3" />
          {allExpanded ? "상세 데이터 모두 접기" : "상세 데이터 모두 펼치기"}
        </button>
      </div>

      <ol className="relative space-y-2.5">
        {ordered.map((tc, idx) => {
          const stepKey = String(tc.id ?? `step-${tc.step_no}-${idx}`);
          const isExpanded = Boolean(expandedKeys[stepKey]);
          const category = getToolCategoryMeta(tc.tool_name, tc.status);
          const timeText = formatTimeOnly(tc.created_at);

          const hasInput =
            tc.input_args_json !== undefined && tc.input_args_json !== null;
          const hasOutput =
            tc.output_result_json !== undefined &&
            tc.output_result_json !== null;

          const statusBadge =
            tc.status === "SUCCESS" ? (
              <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-800">
                <CheckCircle2 className="h-3 w-3" />
                성공
              </span>
            ) : tc.status === "BLOCKED" ? (
              <span className="inline-flex items-center gap-1 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-900">
                <Ban className="h-3 w-3" />
                차단됨
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 text-[10px] font-semibold text-rose-800">
                <XCircle className="h-3 w-3" />
                실패
              </span>
            );

          const isHumanPause = tc.tool_name === "ask_user";

          return (
            <li
              key={stepKey}
              className={`rounded-xl border transition ${
                tc.status === "BLOCKED"
                  ? "border-rose-200 bg-rose-50/40"
                  : tc.status === "FAILED"
                    ? "border-rose-200 bg-white"
                    : isHumanPause
                      ? "border-amber-200 bg-amber-50/30"
                      : "border-slate-200 bg-white"
              } ${compact ? "p-3" : "p-3.5"}`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="inline-flex h-6 min-w-6 items-center justify-center rounded-md bg-slate-900 px-1.5 font-mono text-[10px] font-bold text-white">
                    #{tc.step_no}
                  </span>
                  <span className="font-mono text-xs font-bold text-slate-900">
                    {tc.tool_name}
                  </span>
                  <span
                    className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${category.badgeClass}`}
                  >
                    {category.key === "HUMAN_PAUSE" && (
                      <PauseCircle className="h-3 w-3" />
                    )}
                    {category.key === "BLOCKED" && <Ban className="h-3 w-3" />}
                    {category.label}
                  </span>
                  {statusBadge}
                </div>

                <div className="flex items-center gap-2.5">
                  {tc.duration_ms !== null && tc.duration_ms !== undefined && (
                    <span className="inline-flex items-center gap-1 font-mono text-[11px] text-slate-500">
                      <Clock className="h-3 w-3" />
                      {tc.duration_ms} ms
                    </span>
                  )}
                  {timeText && (
                    <span className="font-mono text-[10px] text-slate-400">
                      {timeText}
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={() => toggleStep(stepKey)}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-700 transition hover:bg-slate-100"
                  >
                    {isExpanded ? (
                      <>
                        <ChevronDown className="h-3 w-3" />
                        접기
                      </>
                    ) : (
                      <>
                        <ChevronRight className="h-3 w-3" />
                        입출력 JSON
                      </>
                    )}
                  </button>
                </div>
              </div>

              {tc.status === "BLOCKED" ? (
                <div className="mt-2.5 flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50/90 px-3 py-2 text-xs text-amber-950">
                  <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-600" />
                  <span className="break-words">
                    {tc.error_message ||
                      "허용되지 않은 도구 호출이 보안 가드레일에 의해 차단되었습니다."}
                  </span>
                </div>
              ) : tc.error_message ? (
                <div className="mt-2.5 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-600" />
                  <span className="break-words">{tc.error_message}</span>
                </div>
              ) : null}

              {isExpanded && (
                <div className="mt-3 grid grid-cols-1 gap-3 border-t border-slate-100 pt-3 lg:grid-cols-2">
                  <div>
                    <div className="mb-1 flex items-center justify-between">
                      <span className="text-[11px] font-bold text-slate-600">
                        입력 파라미터 (JSON)
                      </span>
                    </div>
                    <pre className="max-h-64 overflow-auto rounded-lg border border-slate-200 bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-slate-100">
                      {hasInput ? formatJson(tc.input_args_json) : "{}"}
                    </pre>
                  </div>
                  <div>
                    <div className="mb-1 flex items-center justify-between">
                      <span className="text-[11px] font-bold text-slate-600">
                        실행 결과 (JSON)
                      </span>
                    </div>
                    <pre className="max-h-64 overflow-auto rounded-lg border border-slate-200 bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-emerald-200">
                      {hasOutput
                        ? formatJson(tc.output_result_json)
                        : "null"}
                    </pre>
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
