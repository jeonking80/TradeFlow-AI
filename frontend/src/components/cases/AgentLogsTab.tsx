"use client";

import { useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  Bot,
  ChevronDown,
  ChevronUp,
  Clock,
  GitBranch,
  Terminal,
} from "lucide-react";

import type { CaseDetailResponse } from "@/lib/types";
import { AGENT_RUN_STATUS_META, formatDateTime } from "./helpers";

interface AgentLogsTabProps {
  caseData: CaseDetailResponse;
}

export function AgentLogsTab({ caseData }: AgentLogsTabProps) {
  const [expandedRunId, setExpandedRunId] = useState<number | null>(null);

  const runs = [...caseData.agent_runs].sort(
    (a, b) =>
      new Date(b.started_at).getTime() - new Date(a.started_at).getTime(),
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-slate-900">
            AI Agent 실행 및 도구 호출 감사 로그 ({runs.length}건)
          </h3>
          <p className="mt-0.5 text-xs text-slate-500">
            DB 상태 기반 Pause / Resume 실행 체인 및 허용 도구 12종 호출 이력을
            확인합니다.
          </p>
        </div>
        <Link
          href="/agent"
          className="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3.5 py-2 text-xs font-semibold text-sky-700 transition hover:bg-sky-100"
        >
          <Bot className="h-3.5 w-3.5" />
          AI 업무처리 콘솔 (/agent) 열기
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
            AI 업무처리 콘솔(`/agent`)에서 이 거래 건({caseData.case_no})을
            대상으로 Agent를 실행하면 단계별 도구 호출과 상태 전이가 이곳에
            기록됩니다.
          </p>
          <Link
            href="/agent"
            className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800"
          >
            <Bot className="h-3.5 w-3.5" />
            AI Agent 콘솔로 이동
          </Link>
        </div>
      ) : (
        <div className="space-y-3">
          {runs.map((run) => {
            const runId = run.agent_run_id ?? run.id;
            const statusMeta =
              AGENT_RUN_STATUS_META[run.run_status] ??
              AGENT_RUN_STATUS_META.COMPLETED;
            const isExpanded = expandedRunId === runId;
            const toolCalls = run.tool_calls ?? [];

            return (
              <div
                key={runId}
                className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold text-slate-900">
                        Run #{runId}
                      </span>
                      <span
                        className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${statusMeta.className}`}
                      >
                        {statusMeta.label}
                      </span>
                      {run.stop_reason && (
                        <span className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[10px] font-medium text-slate-700">
                          stop_reason: {run.stop_reason}
                        </span>
                      )}
                      {run.resumed_from_run_id && (
                        <span className="inline-flex items-center gap-1 rounded border border-indigo-200 bg-indigo-50 px-2 py-0.5 font-mono text-[10px] font-medium text-indigo-700">
                          <GitBranch className="h-3 w-3" />
                          resumed from #{run.resumed_from_run_id}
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
                      {run.start_case_status && run.end_case_status && (
                        <span className="font-mono text-slate-600">
                          {run.start_case_status} → {run.end_case_status}
                        </span>
                      )}
                      {run.step_count !== undefined && (
                        <span>Steps: {run.step_count}</span>
                      )}
                    </div>
                  </div>

                  {toolCalls.length > 0 && (
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedRunId(isExpanded ? null : runId)
                      }
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100"
                    >
                      <Terminal className="h-3.5 w-3.5" />
                      도구 호출 ({toolCalls.length})
                      {isExpanded ? (
                        <ChevronUp className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" />
                      )}
                    </button>
                  )}
                </div>

                {run.summary_message && (
                  <p className="mt-2.5 rounded-lg border border-slate-100 bg-slate-50/80 px-3 py-2 text-xs leading-relaxed text-slate-700">
                    {run.summary_message}
                  </p>
                )}

                {run.error_message && (
                  <p className="mt-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                    오류: {run.error_message}
                  </p>
                )}

                {isExpanded && toolCalls.length > 0 && (
                  <div className="mt-3 space-y-2 border-t border-slate-100 pt-3">
                    {toolCalls.map((tc) => (
                      <div
                        key={tc.id ?? `${runId}-${tc.step_no}`}
                        className="rounded-lg border border-slate-200 bg-slate-50/60 p-3 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-[10px] font-bold text-slate-500">
                              STEP {tc.step_no}
                            </span>
                            <span className="font-mono font-semibold text-slate-900">
                              {tc.tool_name}
                            </span>
                            <span
                              className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                                tc.status === "SUCCESS"
                                  ? "bg-emerald-100 text-emerald-800"
                                  : tc.status === "BLOCKED"
                                    ? "bg-amber-100 text-amber-800"
                                    : "bg-rose-100 text-rose-800"
                              }`}
                            >
                              {tc.status}
                            </span>
                          </div>
                          {tc.duration_ms !== null &&
                            tc.duration_ms !== undefined && (
                              <span className="font-mono text-[11px] text-slate-500">
                                {tc.duration_ms} ms
                              </span>
                            )}
                        </div>
                        {tc.error_message && (
                          <div className="mt-1.5 text-rose-700">
                            {tc.error_message}
                          </div>
                        )}
                      </div>
                    ))}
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
