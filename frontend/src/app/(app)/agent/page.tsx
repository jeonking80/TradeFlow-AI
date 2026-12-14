"use client";

import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  AlertCircle,
  ArrowRight,
  Bot,
  ChevronDown,
  ChevronUp,
  Clock,
  Cpu,
  ExternalLink,
  Filter,
  GitBranch,
  Layers,
  Loader2,
  Play,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Wrench,
} from "lucide-react";

import { HumanPauseCard } from "@/components/agent/HumanPauseCard";
import {
  ALLOWED_AGENT_TOOLS,
  TOOL_CATEGORY_META,
  ToolCallTimeline,
} from "@/components/agent/ToolCallTimeline";
import {
  AGENT_RUN_STATUS_META,
  formatAgentStopReason,
  formatApiError,
  formatCaseStatusLabel,
  formatDateTime,
  getBlockedToolCallInfo,
} from "@/components/cases/helpers";
import { ApiError, apiFetch } from "@/lib/api";
import type {
  AgentRunListResponse,
  AgentRunResponse,
  AgentRunStatus,
  CaseListItem,
  CaseListResponse,
  CreateAgentRunRequest,
  ResumeAgentRunRequest,
} from "@/lib/types";

type RunStatusFilter = "ALL" | "PAUSED" | "COMPLETED" | "FAILED";

interface DemoPromptChip {
  id: string;
  label: string;
  prompt: string;
}

const QUICK_DEMO_PROMPTS: DemoPromptChip[] = [
  {
    id: "scenario-1",
    label: "시나리오 1 · 표준 견적 (재고·SRFQ)",
    prompt:
      "Ocean Marine에서 요청한 견적서를 분석하고 재고와 공급업체 단가를 확인해서 영문 견적서를 만들어 줘.",
  },
  {
    id: "scenario-2",
    label: "시나리오 2 · 품목 불일치 후보 제시",
    prompt:
      "품목 번호가 정확히 일치하지 않는 항목을 검색해서 유사 품목 후보를 제시하고 담당자 확인을 요청해 줘.",
  },
  {
    id: "scenario-3",
    label: "시나리오 3 · 신규 거래처 DRAFT 생성",
    prompt:
      "신규 거래처가 감지되면 사내 규정을 검색해서 기본 결제 조건과 함께 DRAFT 고객사를 생성하고 확인을 요청해 줘.",
  },
  {
    id: "scenario-4",
    label: "시나리오 4 · 미등록 공급업체·단가",
    prompt:
      "등록된 공급업체나 단가가 없는 품목이면 카탈로그를 검색하고 담당자에게 공급업체 지정을 요청해 줘.",
  },
  {
    id: "scenario-5",
    label: "시나리오 5 · 회신 비교 및 견적 초안",
    prompt:
      "회신된 공급업체 견적을 비교하고 확정 원가 기준으로 마크업 25% 영문 견적서 초안을 생성해 줘.",
  },
];

const RUN_STATUS_FILTERS: Array<{ value: RunStatusFilter; label: string }> = [
  { value: "ALL", label: "전체" },
  { value: "PAUSED", label: "일시정지" },
  { value: "COMPLETED", label: "완료" },
  { value: "FAILED", label: "실패" },
];

function getRunId(run: AgentRunResponse): number {
  return run.agent_run_id ?? run.id;
}

function formatAgentError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    if (
      err.status === 503 ||
      err.code === "GEMINI_API_KEY_NOT_CONFIGURED" ||
      err.code === "LLM_NOT_CONFIGURED"
    ) {
      return "AI 모델 API 키가 설정되지 않아 AI Agent를 실행할 수 없습니다. 시스템 환경 설정을 확인한 뒤 다시 시도해 주세요.";
    }
    return err.message || fallback;
  }
  return formatApiError(err, fallback);
}

function AgentConsoleContent() {
  const searchParams = useSearchParams();
  const initialCaseParam = searchParams.get("case_id");
  const initialRunParam = searchParams.get("run_id");

  const parsedInitialCaseId =
    initialCaseParam && /^\d+$/.test(initialCaseParam)
      ? initialCaseParam
      : "";
  const parsedInitialRunId =
    initialRunParam && /^\d+$/.test(initialRunParam)
      ? Number(initialRunParam)
      : null;

  // Cases catalog for selectors & case_no resolution
  const [cases, setCases] = useState<CaseListItem[]>([]);
  const [casesLoading, setCasesLoading] = useState(false);

  // Left sidebar filters & runs list
  const [filterCaseId, setFilterCaseId] = useState<string>(parsedInitialCaseId);
  const [filterStatus, setFilterStatus] = useState<RunStatusFilter>("ALL");
  const [runs, setRuns] = useState<AgentRunResponse[]>([]);
  const [runsTotal, setRunsTotal] = useState(0);
  const [runsLoading, setRunsLoading] = useState(true);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [allowlistOpen, setAllowlistOpen] = useState(false);

  // Right console request bar
  const [requestCaseId, setRequestCaseId] =
    useState<string>(parsedInitialCaseId);
  const [prompt, setPrompt] = useState("");
  const [executing, setExecuting] = useState(false);
  const [resumingHeader, setResumingHeader] = useState(false);
  const [consoleError, setConsoleError] = useState<string | null>(null);

  // Selected run detail
  const [activeRun, setActiveRun] = useState<AgentRunResponse | null>(null);
  const [activeRunLoading, setActiveRunLoading] = useState(false);
  const initialSelectionAppliedRef = useRef(false);

  const casesById = useMemo(() => {
    const map = new Map<number, CaseListItem>();
    for (const c of cases) {
      map.set(c.id, c);
    }
    return map;
  }, [cases]);

  const loadCases = useCallback(async () => {
    setCasesLoading(true);
    try {
      const data = await apiFetch<CaseListResponse>(
        "/api/v1/cases?page_size=50",
      );
      setCases(data.items ?? []);
    } catch {
      // Non-fatal: console can still operate by case_id
    } finally {
      setCasesLoading(false);
    }
  }, []);

  const fetchRunDetail = useCallback(async (runId: number) => {
    setActiveRunLoading(true);
    setConsoleError(null);
    try {
      const detail = await apiFetch<AgentRunResponse>(
        `/api/v1/agent/runs/${runId}`,
      );
      setActiveRun(detail);
      if (detail.case_id !== null) {
        setRequestCaseId(String(detail.case_id));
      }
    } catch (err) {
      setConsoleError(
        formatAgentError(err, `Agent 실행(#${runId}) 상세를 불러오지 못했습니다.`),
      );
    } finally {
      setActiveRunLoading(false);
    }
  }, []);

  const loadRuns = useCallback(
    async (opts?: { selectLatestIfNone?: boolean }) => {
      setRunsLoading(true);
      setRunsError(null);
      try {
        const params = new URLSearchParams();
        params.set("page", "1");
        params.set("page_size", "20");
        if (filterCaseId && /^\d+$/.test(filterCaseId)) {
          params.set("case_id", filterCaseId);
        }
        if (filterStatus !== "ALL") {
          params.set("run_status", filterStatus);
        }
        const data = await apiFetch<AgentRunListResponse>(
          `/api/v1/agent/runs?${params.toString()}`,
        );
        const list = data.items ?? [];
        setRuns(list);
        setRunsTotal(data.total ?? list.length);

        if (opts?.selectLatestIfNone && list.length > 0) {
          const firstId = getRunId(list[0]);
          await fetchRunDetail(firstId);
        }
      } catch (err) {
        setRunsError(
          formatAgentError(err, "Agent 실행 이력을 불러오지 못했습니다."),
        );
      } finally {
        setRunsLoading(false);
      }
    },
    [filterCaseId, filterStatus, fetchRunDetail],
  );

  useEffect(() => {
    void loadCases();
  }, [loadCases]);

  // Initial URL param sync & run selection
  useEffect(() => {
    if (!initialSelectionAppliedRef.current) {
      initialSelectionAppliedRef.current = true;
      if (parsedInitialRunId !== null) {
        void loadRuns();
        void fetchRunDetail(parsedInitialRunId);
        return;
      }
      void loadRuns({ selectLatestIfNone: true });
      return;
    }
    void loadRuns();
  }, [loadRuns, fetchRunDetail, parsedInitialRunId]);

  async function handleExecuteRun() {
    const trimmedPrompt = prompt.trim();
    const numericCaseId =
      requestCaseId && /^\d+$/.test(requestCaseId)
        ? Number(requestCaseId)
        : undefined;

    if (!trimmedPrompt && numericCaseId === undefined) {
      setConsoleError("대상 거래 건을 선택하거나 자연어 요청을 입력해 주세요.");
      return;
    }

    setExecuting(true);
    setConsoleError(null);
    try {
      const body: CreateAgentRunRequest = {
        trigger_source: "USER_CHAT",
      };
      if (numericCaseId !== undefined) {
        body.case_id = numericCaseId;
      }
      if (trimmedPrompt) {
        body.user_prompt = trimmedPrompt;
      }

      const createdRun = await apiFetch<AgentRunResponse>("/api/v1/agent/runs", {
        method: "POST",
        body,
      });
      setActiveRun(createdRun);
      await Promise.all([loadRuns(), loadCases()]);
    } catch (err) {
      setConsoleError(
        formatAgentError(err, "AI Agent 실행 중 오류가 발생했습니다."),
      );
    } finally {
      setExecuting(false);
    }
  }

  async function handleHeaderResume() {
    if (!activeRun || activeRun.run_status !== "PAUSED") return;
    const runId = getRunId(activeRun);
    setResumingHeader(true);
    setConsoleError(null);
    try {
      const body: ResumeAgentRunRequest = {
        trigger_source:
          activeRun.stop_reason === "WAITING_SUPPLIER_QUOTES"
            ? "SUPPLIER_QUOTE_UPLOAD"
            : "CLARIFICATION_RESUME",
      };
      if (prompt.trim()) {
        body.user_prompt = prompt.trim();
      }
      const nextRun = await apiFetch<AgentRunResponse>(
        `/api/v1/agent/runs/${runId}/resume`,
        {
          method: "POST",
          body,
        },
      );
      setActiveRun(nextRun);
      await Promise.all([loadRuns(), loadCases()]);
    } catch (err) {
      setConsoleError(
        formatAgentError(err, "AI Agent 재개 중 오류가 발생했습니다."),
      );
    } finally {
      setResumingHeader(false);
    }
  }

  const handlePauseCardResumed = useCallback(
    (newRun: AgentRunResponse) => {
      setActiveRun(newRun);
      void loadRuns();
      void loadCases();
    },
    [loadRuns, loadCases],
  );

  const activeRunId = activeRun ? getRunId(activeRun) : null;
  const activeRunStatusMeta = activeRun
    ? AGENT_RUN_STATUS_META[activeRun.run_status as AgentRunStatus] ??
      AGENT_RUN_STATUS_META.COMPLETED
    : null;
  const activeStopReasonLabel = activeRun
    ? formatAgentStopReason(activeRun.stop_reason)
    : null;
  const activeBlockedInfo = activeRun
    ? getBlockedToolCallInfo(activeRun)
    : { blockedCount: 0, hasSecurityWarning: false };
  const activeCaseBefore =
    activeRun?.case_status_before ?? activeRun?.start_case_status ?? null;
  const activeCaseAfter =
    activeRun?.case_status_after ?? activeRun?.end_case_status ?? null;
  const activeSummary =
    activeRun?.assistant_summary ?? activeRun?.summary_message ?? null;
  const activeCaseObj =
    activeRun?.case_id !== null && activeRun?.case_id !== undefined
      ? casesById.get(activeRun.case_id) ?? null
      : null;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left Sidebar: Agent Runs History & Filters */}
        <aside className="flex flex-col rounded-xl border border-slate-200 bg-white p-4 shadow-sm lg:col-span-4">
          <div className="flex items-center justify-between border-b border-slate-100 pb-3">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                Agent 실행 이력
              </h2>
              <p className="text-[11px] text-slate-500">
                단계별 일시정지 및 재개 실행 체인
              </p>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="rounded-full bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-medium text-slate-600">
                {runsTotal}건
              </span>
              <button
                type="button"
                onClick={() => void loadRuns()}
                disabled={runsLoading}
                title="실행 목록 새로고침"
                className="rounded-lg border border-slate-200 p-1.5 text-slate-600 transition hover:bg-slate-50 disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${runsLoading ? "animate-spin" : ""}`}
                />
              </button>
            </div>
          </div>

          {/* Filters */}
          <div className="mt-3 space-y-2.5 border-b border-slate-100 pb-3">
            <div className="flex items-center gap-1.5">
              <Filter className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              <select
                aria-label="거래 건 필터"
                value={filterCaseId}
                onChange={(e) => setFilterCaseId(e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-800 focus:border-sky-500 focus:bg-white focus:outline-none"
              >
                <option value="">전체 거래 건</option>
                {cases.map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.case_no} · {c.customer_name || "미지정"} (
                    {formatCaseStatusLabel(c.status)})
                  </option>
                ))}
              </select>
            </div>

            <div className="flex flex-wrap gap-1">
              {RUN_STATUS_FILTERS.map((f) => {
                const active = filterStatus === f.value;
                return (
                  <button
                    key={f.value}
                    type="button"
                    onClick={() => setFilterStatus(f.value)}
                    className={`rounded-md border px-2.5 py-1 text-[11px] font-semibold transition ${
                      active
                        ? "border-[#0f172a] bg-[#0f172a] text-white"
                        : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                    }`}
                  >
                    {f.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Runs List */}
          <div className="mt-3 max-h-[460px] flex-1 space-y-2 overflow-y-auto pr-0.5">
            {runsError && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                {runsError}
              </div>
            )}

            {runsLoading && runs.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-10 text-center">
                <Loader2 className="h-5 w-5 animate-spin text-sky-600" />
                <p className="mt-2 text-xs text-slate-500">
                  실행 이력을 불러오는 중...
                </p>
              </div>
            ) : runs.length === 0 ? (
              <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-10 text-center">
                <Clock className="h-6 w-6 text-slate-400" />
                <p className="mt-2 text-xs font-semibold text-slate-700">
                  조건에 맞는 실행 이력이 없습니다
                </p>
                <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
                  우측 콘솔에서 거래 건을 선택하고 AI Agent를 실행해 보세요.
                </p>
              </div>
            ) : (
              runs.map((item) => {
                const itemId = getRunId(item);
                const selected = activeRunId === itemId;
                const statusMeta =
                  AGENT_RUN_STATUS_META[item.run_status] ??
                  AGENT_RUN_STATUS_META.COMPLETED;
                const stopReasonLabel = formatAgentStopReason(item.stop_reason);
                const blockedInfo = getBlockedToolCallInfo(
                  item,
                  selected && activeRun ? activeRun.tool_calls : item.tool_calls,
                );
                const caseInfo =
                  item.case_id !== null
                    ? casesById.get(item.case_id) ?? null
                    : null;

                return (
                  <button
                    key={itemId}
                    type="button"
                    onClick={() => void fetchRunDetail(itemId)}
                    className={`w-full rounded-xl border p-3 text-left transition ${
                      selected
                        ? "border-sky-500 bg-sky-50/60 ring-1 ring-sky-500/30"
                        : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50/70"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <span className="font-mono text-xs font-bold text-slate-900">
                        실행 #{itemId}
                      </span>
                      <span
                        className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold ${statusMeta.className}`}
                      >
                        {statusMeta.label}
                      </span>
                    </div>

                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                      {stopReasonLabel && (
                        <span className="rounded border border-slate-200 bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
                          사유: {stopReasonLabel}
                        </span>
                      )}
                      {item.resumed_from_run_id !== null && (
                        <span className="inline-flex items-center gap-0.5 rounded border border-indigo-200 bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                          <GitBranch className="h-2.5 w-2.5" />
                          실행 #{item.resumed_from_run_id}에서 재개
                        </span>
                      )}
                      {blockedInfo.hasSecurityWarning && (
                        <span className="inline-flex items-center gap-1 rounded border border-rose-300 bg-rose-50 px-1.5 py-0.5 text-[10px] font-semibold text-rose-800">
                          <ShieldAlert className="h-2.5 w-2.5 text-rose-600" />
                          {blockedInfo.blockedCount > 0
                            ? `차단된 도구 호출 ${blockedInfo.blockedCount}건`
                            : "보안 차단 발생"}
                        </span>
                      )}
                    </div>

                    <div className="mt-2 flex flex-wrap items-center justify-between gap-1 text-[11px] text-slate-500">
                      <span className="truncate font-mono font-medium text-slate-700">
                        {caseInfo
                          ? caseInfo.case_no
                          : item.case_id !== null
                            ? `거래 건 #${item.case_id}`
                            : "일반 질의"}
                      </span>
                      <span className="shrink-0 text-[10px]">
                        {item.step_count}단계
                      </span>
                    </div>
                    <div className="mt-1 text-[10px] text-slate-400">
                      {formatDateTime(item.started_at)}
                    </div>
                  </button>
                );
              })
            )}
          </div>

          {/* Collapsible 12-Tool Allowlist Reference Card */}
          <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50">
            <button
              type="button"
              onClick={() => setAllowlistOpen((v) => !v)}
              className="flex w-full items-center justify-between px-3 py-2.5 text-left"
            >
              <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                <Wrench className="h-3.5 w-3.5 text-sky-600" />
                허용 도구 목록 (12종)
              </span>
              {allowlistOpen ? (
                <ChevronUp className="h-3.5 w-3.5 text-slate-500" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5 text-slate-500" />
              )}
            </button>
            {allowlistOpen && (
              <div className="space-y-1.5 border-t border-slate-200 px-3 py-2.5">
                {ALLOWED_AGENT_TOOLS.map((tool) => {
                  const cat = TOOL_CATEGORY_META[tool.category];
                  return (
                    <div
                      key={tool.name}
                      className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-[11px] font-semibold text-slate-900">
                          {tool.name}
                        </span>
                        <span
                          className={`rounded-full border px-1.5 py-0.5 text-[9px] font-semibold ${cat.badgeClass}`}
                        >
                          {cat.label}
                        </span>
                      </div>
                      <p className="mt-0.5 text-[10px] text-slate-500">
                        {tool.description}
                      </p>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </aside>

        {/* Right Main Console */}
        <section className="flex flex-col rounded-xl border border-slate-200 bg-white shadow-sm lg:col-span-8">
          {/* Request Bar */}
          <div className="border-b border-slate-100 p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Bot className="h-5 w-5 text-sky-600" />
                <h2 className="text-sm font-bold text-slate-900">
                  자연어 AI 업무 요청 콘솔
                </h2>
              </div>
              <div className="flex items-center gap-2">
                <label
                  htmlFor="agent-case-select"
                  className="text-xs font-medium text-slate-500"
                >
                  대상 거래 건:
                </label>
                <select
                  id="agent-case-select"
                  value={requestCaseId}
                  onChange={(e) => setRequestCaseId(e.target.value)}
                  disabled={casesLoading && cases.length === 0}
                  className="max-w-[280px] rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 focus:border-sky-500 focus:outline-none"
                >
                  <option value="">거래 건 미지정 (자동 탐색 / 일반 질의)</option>
                  {cases.map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.case_no} · {c.customer_name || "미지정"} (
                      {formatCaseStatusLabel(c.status)})
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="mt-3 flex gap-2">
              <input
                type="text"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !executing) {
                    void handleExecuteRun();
                  }
                }}
                disabled={executing}
                placeholder="예: Ocean Marine에서 요청한 견적서를 분석하고 재고·공급업체 확인 후 견적 초안을 작성해 줘."
                className="flex-1 rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-50"
              />
              <button
                type="button"
                onClick={() => void handleExecuteRun()}
                disabled={executing}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2.5 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {executing ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Play className="h-3.5 w-3.5" />
                )}
                {executing ? "실행 중..." : "실행"}
              </button>
            </div>

            {/* Quick Demo Prompt Chips (Scenarios 1-5) */}
            <div className="mt-3 flex flex-wrap gap-1.5">
              {QUICK_DEMO_PROMPTS.map((chip) => (
                <button
                  key={chip.id}
                  type="button"
                  disabled={executing}
                  onClick={() => setPrompt(chip.prompt)}
                  title={chip.prompt}
                  className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-600 transition hover:border-sky-300 hover:bg-sky-50 hover:text-sky-700 disabled:opacity-50"
                >
                  <Sparkles className="h-3 w-3 shrink-0 text-sky-500" />
                  <span>{chip.label}</span>
                </button>
              ))}
            </div>

            {consoleError && (
              <div className="mt-3 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                <span className="leading-relaxed">{consoleError}</span>
              </div>
            )}
          </div>

          {/* Active Run Detail Area */}
          <div className="flex-1 space-y-5 p-5">
            {activeRunLoading ? (
              <div className="flex flex-col items-center justify-center py-16 text-center">
                <Loader2 className="h-6 w-6 animate-spin text-sky-600" />
                <p className="mt-2.5 text-xs font-medium text-slate-600">
                  Agent 실행 상세 및 도구 호출 로그를 불러오는 중...
                </p>
              </div>
            ) : !activeRun ? (
              <div className="flex flex-col items-center justify-center py-16 text-center">
                <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-slate-100 text-slate-400">
                  <Bot className="h-6 w-6" />
                </div>
                <h3 className="mt-3 text-sm font-bold text-slate-800">
                  실행을 선택하거나 새 AI 업무 요청을 시작하세요
                </h3>
                <p className="mt-1.5 max-w-md text-xs leading-relaxed text-slate-500">
                  대상 거래 건을 선택하고 &apos;실행&apos;을 클릭하면 12개 허용
                  도구의 단계별 호출 타임라인, 입출력 데이터 및 담당자 확인
                  카드가 실시간으로 표시됩니다.
                </p>
              </div>
            ) : (
              <>
                {/* Active Run Header Card */}
                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-sm font-bold text-slate-900">
                          실행 #{activeRunId}
                        </span>
                        {activeRunStatusMeta && (
                          <span
                            className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${activeRunStatusMeta.className}`}
                          >
                            {activeRunStatusMeta.label}
                          </span>
                        )}
                        {activeStopReasonLabel && (
                          <span className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-semibold text-slate-700">
                            사유: {activeStopReasonLabel}
                          </span>
                        )}
                        {activeRun.resumed_from_run_id !== null && (
                          <button
                            type="button"
                            onClick={() =>
                              void fetchRunDetail(
                                activeRun.resumed_from_run_id as number,
                              )
                            }
                            className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-semibold text-indigo-700 transition hover:bg-indigo-100"
                            title="이전 실행 상세 보기"
                          >
                            <GitBranch className="h-3 w-3" />
                            실행 #{activeRun.resumed_from_run_id}에서 재개
                          </button>
                        )}
                        {activeBlockedInfo.hasSecurityWarning && (
                          <span className="inline-flex items-center gap-1 rounded-full border border-rose-300 bg-rose-50 px-2.5 py-0.5 text-[11px] font-semibold text-rose-800">
                            <ShieldAlert className="h-3 w-3 text-rose-600" />
                            {activeBlockedInfo.blockedCount > 0
                              ? `차단된 도구 호출 ${activeBlockedInfo.blockedCount}건`
                              : "보안 차단 발생"}
                          </span>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-600">
                        {activeCaseBefore && activeCaseAfter && (
                          <span className="inline-flex items-center gap-1 rounded bg-white px-2 py-0.5 font-semibold text-slate-800 shadow-2xs">
                            {formatCaseStatusLabel(activeCaseBefore)}
                            <ArrowRight className="h-3 w-3 text-slate-400" />
                            {formatCaseStatusLabel(activeCaseAfter)}
                          </span>
                        )}
                        {activeRun.llm_model && (
                          <span className="inline-flex items-center gap-1 font-mono">
                            <Cpu className="h-3 w-3 text-slate-400" />
                            {activeRun.llm_model}
                          </span>
                        )}
                        <span className="inline-flex items-center gap-1">
                          <Layers className="h-3 w-3 text-slate-400" />
                          실행 단계: {activeRun.step_count}단계
                        </span>
                        {activeRun.total_tokens !== null &&
                          activeRun.total_tokens !== undefined && (
                            <span className="font-mono text-slate-500">
                              토큰: {activeRun.total_tokens.toLocaleString()}
                            </span>
                          )}
                        <span className="inline-flex items-center gap-1 text-slate-500">
                          <Clock className="h-3 w-3" />
                          {formatDateTime(activeRun.started_at)}
                        </span>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {activeRun.case_id !== null && (
                        <Link
                          href={`/cases/${activeRun.case_id}`}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
                        >
                          {activeCaseObj
                            ? `${activeCaseObj.case_no} 상세`
                            : `거래 건 #${activeRun.case_id} 상세`}
                          <ExternalLink className="h-3.5 w-3.5" />
                        </Link>
                      )}

                      {activeRun.run_status === "PAUSED" && (
                        <button
                          type="button"
                          disabled={resumingHeader}
                          onClick={() => void handleHeaderResume()}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-sky-700 disabled:opacity-50"
                        >
                          {resumingHeader ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Play className="h-3.5 w-3.5" />
                          )}
                          Agent 재개
                        </button>
                      )}
                    </div>
                  </div>

                  {activeRun.user_prompt && (
                    <div className="mt-3 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600">
                      <span className="mr-1.5 font-semibold text-slate-800">
                        요청 내용:
                      </span>
                      {activeRun.user_prompt}
                    </div>
                  )}

                  {activeSummary && (
                    <div className="mt-3 rounded-lg border border-sky-200/80 bg-white px-3.5 py-3 text-xs leading-relaxed text-slate-800">
                      <div className="mb-1 flex items-center gap-1.5 text-[11px] font-bold text-sky-800">
                        <Bot className="h-3.5 w-3.5" />
                        Agent 실행 요약
                      </div>
                      <p className="whitespace-pre-wrap">{activeSummary}</p>
                    </div>
                  )}

                  {activeRun.error_message && (
                    <div className="mt-3 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
                      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                      <span className="break-words">
                        오류: {activeRun.error_message}
                      </span>
                    </div>
                  )}
                </div>

                {/* Security Guardrail Blocked Tool Call Warning Banner */}
                {activeBlockedInfo.hasSecurityWarning && (
                  <div
                    role="alert"
                    className="flex items-start gap-3 rounded-xl border border-amber-300 bg-amber-50/90 px-4 py-3 text-xs text-amber-950 shadow-2xs"
                  >
                    <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-rose-600" />
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="font-bold text-rose-900">
                          보안 가드레일 경고 · 허용되지 않은 도구 호출이 자동
                          차단되었습니다
                        </p>
                        <span className="inline-flex items-center rounded-full border border-rose-300 bg-rose-100 px-2 py-0.5 text-[10px] font-bold text-rose-800">
                          {activeBlockedInfo.blockedCount > 0
                            ? `차단된 도구 호출 ${activeBlockedInfo.blockedCount}건`
                            : "보안 차단 발생"}
                        </span>
                      </div>
                      <p className="leading-relaxed text-amber-900">
                        허용 도구 목록에 포함되지 않거나 담당자 전용 승인
                        범위(견적 승인, 수주 확정, 발주서·송장 생성 등)에
                        해당하는 호출 시도가 보안 가드레일에 의해 즉시
                        차단되었습니다. 아래 도구 호출 타임라인에서 상세 차단
                        이력을 확인하실 수 있습니다.
                      </p>
                    </div>
                  </div>
                )}

                {/* Human Pause / Resume Card */}
                {activeRun.run_status === "PAUSED" && (
                  <HumanPauseCard
                    run={activeRun}
                    onResumed={handlePauseCardResumed}
                    onCaseUpdated={() => void loadCases()}
                  />
                )}

                {/* Tool Call Timeline */}
                <ToolCallTimeline toolCalls={activeRun.tool_calls ?? []} />
              </>
            )}
          </div>

          {/* Mandatory Safety Guardrail Footer */}
          <div className="flex items-center gap-2 rounded-b-xl border-t border-amber-200 bg-amber-50/80 px-5 py-3 text-xs font-medium text-amber-900">
            <ShieldAlert className="h-4 w-4 shrink-0 text-amber-600" />
            <span>
              승인, 수주 확정, 발주서·송장 생성은 AI가 아닌 담당자 화면에서만
              실행됩니다.
            </span>
          </div>
        </section>
      </div>
    </div>
  );
}

export default function AgentConsolePage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-[360px] flex-col items-center justify-center rounded-xl border border-slate-200 bg-white p-8 shadow-sm">
          <Loader2 className="h-7 w-7 animate-spin text-sky-600" />
          <p className="mt-3 text-xs font-medium text-slate-600">
            AI 업무처리 콘솔을 불러오는 중...
          </p>
        </div>
      }
    >
      <AgentConsoleContent />
    </Suspense>
  );
}
