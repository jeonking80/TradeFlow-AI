"use client";

import { useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  ArrowRight,
  Bot,
  ChevronDown,
  ChevronUp,
  Clock,
  ExternalLink,
  GitBranch,
  Loader2,
  Play,
  ShieldAlert,
  Terminal,
} from "lucide-react";

import { ToolCallTimeline } from "@/components/agent/ToolCallTimeline";
import { apiFetch } from "@/lib/api";
import type { AgentRunResponse, CaseDetailResponse } from "@/lib/types";
import {
  AGENT_RUN_STATUS_META,
  formatAgentStopReason,
  formatApiError,
  formatCaseStatusLabel,
  formatDateTime,
  getBlockedToolCallInfo,
} from "./helpers";

interface AgentLogsTabProps {
  caseData: CaseDetailResponse;
}

export function AgentLogsTab({ caseData }: AgentLogsTabProps) {
  const [expandedRunId, setExpandedRunId] = useState<number | null>(null);
  const [runDetailsById, setRunDetailsById] = useState<
    Record<number, AgentRunResponse>
  >({});
  const [loadingRunId, setLoadingRunId] = useState<number | null>(null);
  const [detailErrorById, setDetailErrorById] = useState<
    Record<number, string>
  >({});

  const runs = [...caseData.agent_runs].sort(
    (a, b) =>
      new Date(b.started_at).getTime() - new Date(a.started_at).getTime(),
  );

  async function handleToggleExpand(
    runId: number,
    hasInlineToolCalls: boolean,
  ) {
    if (expandedRunId === runId) {
      setExpandedRunId(null);
      return;
    }
    setExpandedRunId(runId);

    if (hasInlineToolCalls || runDetailsById[runId]) {
      return;
    }

    setLoadingRunId(runId);
    setDetailErrorById((prev) => {
      const next = { ...prev };
      delete next[runId];
      return next;
    });

    try {
      const detail = await apiFetch<AgentRunResponse>(
        `/api/v1/agent/runs/${runId}`,
      );
      setRunDetailsById((prev) => ({ ...prev, [runId]: detail }));
    } catch (err) {
      setDetailErrorById((prev) => ({
        ...prev,
        [runId]: formatApiError(
          err,
          `실행(#${runId})의 도구 호출 상세를 불러오지 못했습니다.`,
        ),
      }));
    } finally {
      setLoadingRunId((prev) => (prev === runId ? null : prev));
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-slate-900">
            AI Agent 실행 및 도구 호출 감사 로그 ({runs.length}건)
          </h3>
          <p className="mt-0.5 text-xs text-slate-500">
            거래 진행 중 실행된 AI 업무 처리 이력과 단계별 허용 도구 호출 내역을
            확인합니다.
          </p>
        </div>
        <Link
          href={`/agent?case_id=${caseData.id}`}
          className="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3.5 py-2 text-xs font-semibold text-sky-700 transition hover:bg-sky-100"
        >
          <Bot className="h-3.5 w-3.5" />
          AI 업무처리 콘솔 열기
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>

      {runs.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-6 py-12 text-center">
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-xl bg-slate-100 text-slate-400">
            <Bot className="h-5 w-5" />
          </div>
          <p className="mt-3 text-sm font-semibold text-slate-800">
            아직 이 거래 건에 대한 AI Agent 실행 이력이 없습니다
          </p>
          <p className="mt-1 text-xs text-slate-500">
            AI 업무처리 콘솔에서 이 거래 건({caseData.case_no})을 대상으로
            업무 처리를 실행하면 단계별 도구 호출과 상태 변경 이력이 이곳에
            기록됩니다.
          </p>
          <Link
            href={`/agent?case_id=${caseData.id}`}
            className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800"
          >
            <Bot className="h-3.5 w-3.5" />
            AI Agent 콘솔에서 실행
          </Link>
        </div>
      ) : (
        <div className="space-y-3">
          {runs.map((run) => {
            const runId = run.agent_run_id ?? run.id;
            const detail = runDetailsById[runId];
            const statusMeta =
              AGENT_RUN_STATUS_META[run.run_status] ??
              AGENT_RUN_STATUS_META.COMPLETED;
            const isExpanded = expandedRunId === runId;
            const inlineToolCalls = run.tool_calls ?? [];
            const toolCalls =
              detail?.tool_calls ??
              (inlineToolCalls.length > 0 ? inlineToolCalls : []);
            const stepCount = detail?.step_count ?? run.step_count ?? toolCalls.length;
            const statusBefore =
              detail?.case_status_before ??
              detail?.start_case_status ??
              run.case_status_before ??
              run.start_case_status ??
              null;
            const statusAfter =
              detail?.case_status_after ??
              detail?.end_case_status ??
              run.case_status_after ??
              run.end_case_status ??
              null;
            const summaryText =
              detail?.assistant_summary ??
              detail?.summary_message ??
              run.assistant_summary ??
              run.summary_message ??
              null;
            const errorText = detail?.error_message ?? run.error_message ?? null;
            const stopReasonLabel = formatAgentStopReason(
              detail?.stop_reason ?? run.stop_reason,
            );
            const blockedInfo = getBlockedToolCallInfo(
              {
                tool_calls: toolCalls,
                assistant_summary:
                  detail?.assistant_summary ?? run.assistant_summary,
                summary_message: detail?.summary_message ?? run.summary_message,
              },
              toolCalls,
            );
            const isLoadingDetail = loadingRunId === runId;
            const detailError = detailErrorById[runId] ?? null;

            return (
              <div
                key={runId}
                className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold text-slate-900">
                        실행 #{runId}
                      </span>
                      <span
                        className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${statusMeta.className}`}
                      >
                        {statusMeta.label}
                      </span>
                      {stopReasonLabel && (
                        <span className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                          사유: {stopReasonLabel}
                        </span>
                      )}
                      {run.resumed_from_run_id !== null && (
                        <span className="inline-flex items-center gap-1 rounded border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700">
                          <GitBranch className="h-3 w-3" />
                          실행 #{run.resumed_from_run_id}에서 재개
                        </span>
                      )}
                      {blockedInfo.hasSecurityWarning && (
                        <span className="inline-flex items-center gap-1 rounded-full border border-rose-300 bg-rose-50 px-2 py-0.5 text-[11px] font-semibold text-rose-800">
                          <ShieldAlert className="h-3 w-3 text-rose-600" />
                          {blockedInfo.blockedCount > 0
                            ? `차단된 도구 호출 ${blockedInfo.blockedCount}건`
                            : "보안 차단 발생"}
                        </span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
                      <span className="inline-flex items-center gap-1">
                        <Clock className="h-3 w-3" />
                        시작: {formatDateTime(run.started_at)}
                      </span>
                      {run.finished_at && (
                        <span>종료: {formatDateTime(run.finished_at)}</span>
                      )}
                      {statusBefore && statusAfter && (
                        <span className="font-medium text-slate-600">
                          {formatCaseStatusLabel(statusBefore)} →{" "}
                          {formatCaseStatusLabel(statusAfter)}
                        </span>
                      )}
                      <span>실행 단계: {stepCount}단계</span>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {run.run_status === "PAUSED" && (
                      <Link
                        href={`/agent?case_id=${caseData.id}&run_id=${runId}`}
                        className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1.5 text-xs font-semibold text-white transition hover:bg-amber-700"
                      >
                        <Play className="h-3 w-3" />
                        재개
                      </Link>
                    )}

                    <Link
                      href={`/agent?case_id=${caseData.id}&run_id=${runId}`}
                      className="inline-flex items-center gap-1 rounded-lg border border-sky-200 bg-sky-50 px-2.5 py-1.5 text-xs font-medium text-sky-700 transition hover:bg-sky-100"
                    >
                      콘솔에서 보기
                      <ExternalLink className="h-3 w-3" />
                    </Link>

                    <button
                      type="button"
                      onClick={() =>
                        void handleToggleExpand(
                          runId,
                          inlineToolCalls.length > 0,
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100"
                    >
                      <Terminal className="h-3.5 w-3.5" />
                      도구 호출 ({stepCount})
                      {isExpanded ? (
                        <ChevronUp className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" />
                      )}
                    </button>
                  </div>
                </div>

                {blockedInfo.hasSecurityWarning && (
                  <div
                    role="alert"
                    className="mt-2.5 flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50/90 px-3 py-2 text-xs text-amber-950"
                  >
                    <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                    <span className="leading-relaxed">
                      허용되지 않은 도구 또는 담당자 승인 전용 작업 호출 시도가
                      보안 가드레일에 의해 자동 차단되었습니다.
                    </span>
                  </div>
                )}

                {summaryText && (
                  <p className="mt-2.5 whitespace-pre-wrap rounded-lg border border-slate-100 bg-slate-50/80 px-3 py-2 text-xs leading-relaxed text-slate-700">
                    {summaryText}
                  </p>
                )}

                {errorText && (
                  <p className="mt-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                    오류: {errorText}
                  </p>
                )}

                {isExpanded && (
                  <div className="mt-3 border-t border-slate-100 pt-3">
                    {isLoadingDetail ? (
                      <div className="flex items-center justify-center gap-2 py-6 text-xs text-slate-500">
                        <Loader2 className="h-4 w-4 animate-spin text-sky-600" />
                        도구 호출 입출력 로그를 불러오는 중...
                      </div>
                    ) : detailError ? (
                      <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                        <AlertCircle className="h-4 w-4 shrink-0" />
                        <span>{detailError}</span>
                      </div>
                    ) : (
                      <ToolCallTimeline
                        toolCalls={toolCalls}
                        compact
                        emptyMessage="이 실행에 기록된 도구 호출이 없습니다."
                      />
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
