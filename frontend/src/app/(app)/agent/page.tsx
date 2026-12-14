"use client";

import { useState } from "react";
import {
  Bot,
  Clock,
  Play,
  ShieldAlert,
  Sparkles,
  Wrench,
} from "lucide-react";

const QUICK_PROMPTS = [
  "Ocean Marine에서 요청한 견적서를 분석하고 재고와 공급업체 단가를 확인해서 영문 견적서를 만들어 줘.",
  "품목 번호가 불일치하는 경우 유사 품목 후보를 제시하고 담당자 확인을 요청해 줘.",
  "신규 거래처가 감지되면 사내 규정을 검색해서 기본 결제 조건과 함께 DRAFT 고객사를 생성해 줘.",
];

const ALLOWED_TOOLS = [
  { name: "analyze_document", category: "Extraction" },
  { name: "search_customer", category: "Read-Only" },
  { name: "create_customer_draft", category: "Draft-Only" },
  { name: "search_product", category: "Read-Only" },
  { name: "check_inventory", category: "Read-Only" },
  { name: "request_supplier_quote", category: "Draft-Only" },
  { name: "compare_supplier_quotes", category: "Deterministic" },
  { name: "calculate_price", category: "Deterministic" },
  { name: "create_quotation", category: "Draft-Only" },
  { name: "search_knowledge", category: "Read-Only" },
  { name: "ask_user", category: "Human Pause" },
  { name: "draft_email", category: "Draft-Only" },
];

export default function AgentConsolePage() {
  const [selectedCase, setSelectedCase] = useState("CASE-2026-001");
  const [prompt, setPrompt] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  function handleRunPreview() {
    if (!prompt.trim()) return;
    setNotice(
      "AI Agent 실행 API(POST /api/v1/agent/runs)는 STEP 6에서 연결됩니다. 현재 12종 허용 도구 Allowlist 및 Pause/Resume 콘솔 셸이 준비되어 있습니다.",
    );
  }

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left Run History Sidebar */}
        <aside className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm lg:col-span-4">
          <div className="flex items-center justify-between border-b border-slate-100 pb-3">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                Agent 실행 이력
              </h2>
              <p className="text-[11px] text-slate-500">
                DB 스냅샷 기반 Pause / Resume 세션
              </p>
            </div>
            <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
              0 runs
            </span>
          </div>

          <div className="mt-6 flex flex-col items-center justify-center rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-10 text-center">
            <Clock className="h-6 w-6 text-slate-400" />
            <p className="mt-2 text-xs font-semibold text-slate-700">
              실행 이력이 아직 없습니다
            </p>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
              STEP 6 연동 후 거래 건별 Agent 실행 상태(`RUNNING`, `PAUSED`,
              `COMPLETED`, `FAILED`)와 중단 사유(`stop_reason`)가 표시됩니다.
            </p>
          </div>

          <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
              <Wrench className="h-3.5 w-3.5 text-sky-600" />
              허용 도구 Allowlist (12종)
            </div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {ALLOWED_TOOLS.map((tool) => (
                <span
                  key={tool.name}
                  className="rounded border border-slate-200 bg-white px-2 py-0.5 font-mono text-[10px] text-slate-700"
                >
                  {tool.name}
                </span>
              ))}
            </div>
          </div>
        </aside>

        {/* Right Main Console */}
        <section className="flex flex-col rounded-xl border border-slate-200 bg-white shadow-sm lg:col-span-8">
          {/* Prompt Bar */}
          <div className="border-b border-slate-100 p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Bot className="h-5 w-5 text-sky-600" />
                <h2 className="text-sm font-bold text-slate-900">
                  자연어 AI 업무 요청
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
                  value={selectedCase}
                  onChange={(e) => setSelectedCase(e.target.value)}
                  className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 focus:border-sky-500 focus:outline-none"
                >
                  <option value="CASE-2026-001">
                    CASE-2026-001 (Ocean Marine · 예정)
                  </option>
                  <option value="NEW">새 자연어 요청 (자동 매칭)</option>
                </select>
              </div>
            </div>

            <div className="mt-3 flex gap-2">
              <input
                type="text"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleRunPreview();
                }}
                placeholder="예: Ocean Marine에서 요청한 견적서를 분석하고 재고·공급업체 확인 후 견적 초안을 작성해 줘."
                className="flex-1 rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20"
              />
              <button
                type="button"
                onClick={handleRunPreview}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2.5 text-xs font-semibold text-white transition hover:bg-slate-800"
              >
                <Play className="h-3.5 w-3.5" />
                실행
              </button>
            </div>

            {/* Quick Prompt Chips */}
            <div className="mt-3 flex flex-wrap gap-1.5">
              {QUICK_PROMPTS.map((q) => (
                <button
                  key={q}
                  type="button"
                  onClick={() => setPrompt(q)}
                  className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-[11px] text-slate-600 transition hover:border-sky-300 hover:bg-sky-50 hover:text-sky-700"
                >
                  <Sparkles className="h-3 w-3 text-sky-500" />
                  <span className="max-w-xs truncate">{q}</span>
                </button>
              ))}
            </div>

            {notice && (
              <div className="mt-3 rounded-lg border border-sky-200 bg-sky-50 px-3.5 py-2.5 text-xs text-sky-800">
                {notice}
              </div>
            )}
          </div>

          {/* Tool Call Timeline Placeholder */}
          <div className="flex flex-1 flex-col items-center justify-center p-10 text-center">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-slate-100 text-slate-400">
              <Bot className="h-6 w-6" />
            </div>
            <h3 className="mt-3 text-sm font-bold text-slate-800">
              도구 호출 타임라인 및 Human Pause 응답 영역
            </h3>
            <p className="mt-1.5 max-w-md text-xs leading-relaxed text-slate-500">
              Agent가 호출한 각 단계의 도구명, 분류 배지(Read-Only / Extraction /
              Deterministic / Draft-Only / Human Pause), 소요 시간(ms), 입출력
              JSON 및 담당자 확인 응답 카드가 이곳에 실시간으로 표시됩니다.
            </p>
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
