"use client";

import { use, useCallback, useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  Bot,
  Calculator,
  CheckCircle2,
  FileSearch,
  Loader2,
  Lock,
  RefreshCw,
  Scale,
  Truck,
  X,
  XCircle,
} from "lucide-react";

import { AgentLogsTab } from "@/components/cases/AgentLogsTab";
import { OverviewOcrTab } from "@/components/cases/OverviewOcrTab";
import { PoInvoiceTab } from "@/components/cases/PoInvoiceTab";
import { QuotationTab } from "@/components/cases/QuotationTab";
import { StatusStepper } from "@/components/cases/StatusStepper";
import { SupplierQuotesTab } from "@/components/cases/SupplierQuotesTab";
import { formatApiError, formatDateTime } from "@/components/cases/helpers";
import { StatusBadge } from "@/components/common/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { CaseDetailResponse } from "@/lib/types";

type CaseTabKey =
  | "overview"
  | "supplier-quotes"
  | "quotation"
  | "po-invoice"
  | "agent-logs";

const CASE_TABS: Array<{
  key: CaseTabKey;
  label: string;
  icon: typeof FileSearch;
}> = [
  { key: "overview", label: "Overview & OCR", icon: FileSearch },
  { key: "supplier-quotes", label: "Supplier Quotes", icon: Scale },
  { key: "quotation", label: "Quotation & Approval", icon: Calculator },
  { key: "po-invoice", label: "PO & Invoice", icon: Truck },
  { key: "agent-logs", label: "Agent Logs", icon: Bot },
];

export default function CaseDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const { isManager } = useAuth();

  const [caseData, setCaseData] = useState<CaseDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<CaseTabKey>("overview");

  // Header action states
  const [confirmingOrder, setConfirmingOrder] = useState(false);
  const [headerNotice, setHeaderNotice] = useState<string | null>(null);
  const [headerError, setHeaderError] = useState<string | null>(null);

  // Cancel modal state
  const [cancelModalOpen, setCancelModalOpen] = useState(false);
  const [cancelReason, setCancelReason] = useState("");
  const [submittingCancel, setSubmittingCancel] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);

  const loadCase = useCallback(
    async (silent = false) => {
      if (silent) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setError(null);
      try {
        const data = await apiFetch<CaseDetailResponse>(`/api/v1/cases/${id}`);
        setCaseData(data);
      } catch (err) {
        setError(
          formatApiError(err, `거래 건(#${id}) 상세 정보를 불러오지 못했습니다.`),
        );
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [id],
  );

  useEffect(() => {
    void loadCase(false);
  }, [loadCase]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const tabParam = new URLSearchParams(window.location.search).get("tab");
    if (
      tabParam === "overview" ||
      tabParam === "supplier-quotes" ||
      tabParam === "quotation" ||
      tabParam === "po-invoice" ||
      tabParam === "agent-logs"
    ) {
      setActiveTab(tabParam);
    }
  }, []);

  const handleRefresh = useCallback(async () => {
    await loadCase(true);
  }, [loadCase]);

  async function handleConfirmOrder() {
    if (!caseData) return;
    setConfirmingOrder(true);
    setHeaderError(null);
    setHeaderNotice(null);
    try {
      await apiFetch(`/api/v1/cases/${caseData.id}/confirm-order`, {
        method: "POST",
      });
      await handleRefresh();
      setHeaderNotice("수주가 확정되었습니다 (APPROVED → ORDERED).");
      setActiveTab("po-invoice");
    } catch (err) {
      setHeaderError(formatApiError(err, "수주 확정에 실패했습니다."));
    } finally {
      setConfirmingOrder(false);
    }
  }

  async function handleSubmitCancel(e: FormEvent) {
    e.preventDefault();
    if (!caseData) return;
    if (!cancelReason.trim()) {
      setCancelError("거래 종료 사유를 반드시 입력해 주세요.");
      return;
    }
    setSubmittingCancel(true);
    setCancelError(null);
    try {
      await apiFetch(`/api/v1/cases/${caseData.id}/cancel`, {
        method: "POST",
        body: { cancel_reason: cancelReason.trim() },
      });
      setCancelModalOpen(false);
      setCancelReason("");
      await handleRefresh();
      setHeaderNotice("거래 건이 종료(CANCELLED) 처리되었습니다.");
    } catch (err) {
      setCancelError(formatApiError(err, "거래 종료 처리에 실패했습니다."));
    } finally {
      setSubmittingCancel(false);
    }
  }

  if (loading && !caseData) {
    return (
      <div className="flex min-h-[360px] flex-col items-center justify-center rounded-xl border border-slate-200 bg-white p-8 shadow-sm">
        <Loader2 className="h-7 w-7 animate-spin text-sky-600" />
        <p className="mt-3 text-xs font-medium text-slate-600">
          거래 건 상세 워크스페이스를 불러오는 중...
        </p>
      </div>
    );
  }

  if (error || !caseData) {
    return (
      <div className="rounded-xl border border-rose-200 bg-white p-8 text-center shadow-sm">
        <AlertCircle className="mx-auto h-8 w-8 text-rose-500" />
        <h2 className="mt-3 text-base font-bold text-slate-900">
          거래 건을 불러올 수 없습니다
        </h2>
        <p className="mt-1 text-xs text-rose-700">{error}</p>
        <div className="mt-5 flex items-center justify-center gap-2">
          <Link
            href="/cases"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            목록으로 돌아가기
          </Link>
          <button
            type="button"
            onClick={() => void loadCase(false)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            다시 시도
          </button>
        </div>
      </div>
    );
  }

  const currentStatus = caseData.status;
  const hasErpSyncedPo = caseData.purchase_orders.some(
    (po) => po.status === "ERP_SYNCED",
  );
  const isTerminalStatus =
    currentStatus === "INVOICED" || currentStatus === "CANCELLED";
  const requiresManagerToCancel =
    currentStatus === "ORDERED" && hasErpSyncedPo;
  const blockedCancelByRole = requiresManagerToCancel && !isManager;
  const canCancel = !isTerminalStatus && !blockedCancelByRole;
  const canRunOrResumeAgent =
    currentStatus === "RECEIVED" ||
    currentStatus === "NEEDS_CLARIFICATION" ||
    currentStatus === "WAITING_SUPPLIER_QUOTES";

  const pendingClarificationCount = caseData.clarifications.filter(
    (c) => c.status === "PENDING",
  ).length;
  const unconfirmedSurcharge =
    caseData.requires_manual_surcharge && !caseData.surcharge_confirmed;
  const hasLowMarginActiveQuotation = caseData.quotations.some(
    (q) =>
      q.is_below_min_margin &&
      (q.status === "PENDING_APPROVAL" || q.status === "DRAFT"),
  );

  function getTabBadge(key: CaseTabKey) {
    if (!caseData) return null;
    if (key === "overview") {
      if (pendingClarificationCount > 0 || unconfirmedSurcharge) {
        return (
          <span className="inline-flex items-center rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-800">
            !
          </span>
        );
      }
      return (
        <span className="rounded-full bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
          {caseData.items.length}
        </span>
      );
    }
    if (key === "supplier-quotes") {
      const count =
        caseData.supplier_quotes.length + caseData.supplier_rfqs.length;
      if (count === 0) return null;
      return (
        <span className="rounded-full bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
          {caseData.supplier_rfqs.length}/{caseData.supplier_quotes.length}
        </span>
      );
    }
    if (key === "quotation") {
      if (caseData.quotations.length === 0) return null;
      return (
        <span
          className={`rounded-full px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
            hasLowMarginActiveQuotation
              ? "bg-rose-100 text-rose-700"
              : "bg-slate-100 text-slate-600"
          }`}
        >
          {caseData.quotations.length}
        </span>
      );
    }
    if (key === "po-invoice") {
      const count = caseData.purchase_orders.length + caseData.invoices.length;
      if (count === 0) return null;
      return (
        <span className="rounded-full bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
          {count}
        </span>
      );
    }
    if (key === "agent-logs") {
      if (caseData.agent_runs.length === 0) return null;
      return (
        <span className="rounded-full bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
          {caseData.agent_runs.length}
        </span>
      );
    }
    return null;
  }

  return (
    <div className="space-y-5">
      {/* Top Case Header & Stepper */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <Link
              href="/cases"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-900"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              거래 건 목록으로 돌아가기
            </Link>
            <div className="mt-2 flex flex-wrap items-center gap-2.5">
              <h2 className="font-mono text-xl font-bold tracking-tight text-slate-900">
                {caseData.case_no}
              </h2>
              <StatusBadge status={currentStatus} showCode />
              <span className="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-700">
                {caseData.incoterms} · USD
              </span>
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
              <span>
                고객사:{" "}
                <strong className="text-slate-800">
                  {caseData.customer_name || "미지정"}
                </strong>
                {caseData.customer_country
                  ? ` (${caseData.customer_country})`
                  : ""}
              </span>
              <span>·</span>
              <span>
                {caseData.port_of_loading}
                {caseData.port_of_discharge
                  ? ` → ${caseData.port_of_discharge}`
                  : ""}
              </span>
              <span>·</span>
              <span>최근 갱신: {formatDateTime(caseData.updated_at)}</span>
            </div>
          </div>

          {/* Header Action Bar */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleRefresh()}
              disabled={refreshing}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
              />
              새로고침
            </button>

            {canRunOrResumeAgent ? (
              <Link
                href={`/agent?case_id=${caseData.id}`}
                className="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs font-semibold text-sky-700 transition hover:bg-sky-100"
              >
                <Bot className="h-3.5 w-3.5" />
                AI Agent 실행 / 재개
              </Link>
            ) : (
              <button
                type="button"
                disabled
                title="AI Agent 실행/재개는 RECEIVED, NEEDS_CLARIFICATION, WAITING_SUPPLIER_QUOTES 상태에서만 가능합니다"
                className="inline-flex cursor-not-allowed items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-100 px-3 py-2 text-xs font-semibold text-slate-400"
              >
                <Bot className="h-3.5 w-3.5" />
                AI Agent 실행 / 재개
              </button>
            )}

            {currentStatus === "APPROVED" && (
              <button
                type="button"
                onClick={handleConfirmOrder}
                disabled={confirmingOrder}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-indigo-700 disabled:opacity-50"
              >
                {confirmingOrder ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <CheckCircle2 className="h-3.5 w-3.5" />
                )}
                수주 확정
              </button>
            )}

            <button
              type="button"
              disabled={!canCancel}
              onClick={() => {
                setCancelError(null);
                setCancelReason("");
                setCancelModalOpen(true);
              }}
              title={
                isTerminalStatus
                  ? "이미 완료(INVOICED) 또는 종료(CANCELLED)된 거래 건입니다"
                  : blockedCancelByRole
                    ? "ERP 동기화 발주서가 있어 MANAGER 권한이 필요합니다"
                    : "거래 종료 사유 입력 후 취소 처리"
              }
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-semibold transition ${
                canCancel
                  ? "border-rose-200 bg-rose-50 text-rose-700 hover:bg-rose-100"
                  : "cursor-not-allowed border-rose-200 bg-rose-50/40 text-rose-400"
              }`}
            >
              {blockedCancelByRole ? (
                <Lock className="h-3.5 w-3.5" />
              ) : (
                <XCircle className="h-3.5 w-3.5" />
              )}
              거래 종료 (CANCELLED)
            </button>
          </div>
        </div>

        {/* CIF Unconfirmed Surcharge Banner */}
        {unconfirmedSurcharge && !isTerminalStatus && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
              <span>
                <strong>{caseData.incoterms}</strong> 조건은 운임·보험료가 자동
                계산되지 않습니다. Overview 또는 Quotation 탭에서 부대비용을 수동
                입력하고 확정(`surcharge_confirmed`)해 주세요.
              </span>
            </div>
            <button
              type="button"
              onClick={() => setActiveTab("overview")}
              className="rounded-md border border-amber-400 bg-white px-2.5 py-1 text-[11px] font-semibold text-amber-900 hover:bg-amber-100"
            >
              부대비용 입력 이동
            </button>
          </div>
        )}

        {headerNotice && (
          <div className="mt-4 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-900">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{headerNotice}</span>
          </div>
        )}
        {headerError && (
          <div className="mt-4 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{headerError}</span>
          </div>
        )}

        {/* 7-Step Horizontal Status Stepper (+ CANCELLED banner) */}
        <StatusStepper
          status={currentStatus}
          previousStatus={caseData.previous_status}
          cancelReason={caseData.cancel_reason}
          cancelledAt={caseData.cancelled_at}
        />
      </div>

      {/* 5-Tab Workspace Navigation */}
      <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
        <div className="flex overflow-x-auto border-b border-slate-200 px-3">
          {CASE_TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => setActiveTab(tab.key)}
                className={`inline-flex shrink-0 items-center gap-2 border-b-2 px-4 py-3.5 text-xs font-semibold transition ${
                  active
                    ? "border-sky-600 text-sky-700"
                    : "border-transparent text-slate-500 hover:border-slate-300 hover:text-slate-800"
                }`}
              >
                <Icon className="h-4 w-4" />
                <span>{tab.label}</span>
                {getTabBadge(tab.key)}
              </button>
            );
          })}
        </div>

        {/* Active Tab Content */}
        <div className="p-6">
          {activeTab === "overview" && (
            <OverviewOcrTab caseData={caseData} onRefresh={handleRefresh} />
          )}
          {activeTab === "supplier-quotes" && (
            <SupplierQuotesTab
              caseData={caseData}
              onRefresh={handleRefresh}
              onSwitchTab={(t) => setActiveTab(t)}
            />
          )}
          {activeTab === "quotation" && (
            <QuotationTab
              caseData={caseData}
              onRefresh={handleRefresh}
              onSwitchTab={(t) => setActiveTab(t)}
            />
          )}
          {activeTab === "po-invoice" && (
            <PoInvoiceTab caseData={caseData} onRefresh={handleRefresh} />
          )}
          {activeTab === "agent-logs" && <AgentLogsTab caseData={caseData} />}
        </div>
      </div>

      {/* Cancel Case Modal */}
      {cancelModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <h3 className="text-sm font-bold text-slate-900">
                거래 건 종료 (CANCELLED)
              </h3>
              <button
                type="button"
                onClick={() => setCancelModalOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handleSubmitCancel} className="space-y-4 p-5">
              <div className="rounded-lg border border-rose-200 bg-rose-50/70 p-3 text-xs text-rose-900">
                <strong>{caseData.case_no}</strong> 거래 건을 종료(`CANCELLED`)
                상태로 변경합니다. 종료 후에는 상태 전이 및 견적/발주/송장
                발행이 불가합니다.
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-700">
                  거래 종료 사유 <span className="text-rose-600">*</span>
                </label>
                <textarea
                  rows={3}
                  required
                  value={cancelReason}
                  onChange={(e) => setCancelReason(e.target.value)}
                  placeholder="예: 고객사 예산 취소로 인한 미수주 종료"
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                />
              </div>
              {cancelError && (
                <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                  {cancelError}
                </div>
              )}
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setCancelModalOpen(false)}
                  className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  취소
                </button>
                <button
                  type="submit"
                  disabled={submittingCancel}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                >
                  {submittingCancel && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  거래 종료 확정
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
