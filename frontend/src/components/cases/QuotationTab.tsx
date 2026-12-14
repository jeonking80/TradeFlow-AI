"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Calculator,
  Check,
  CheckCircle2,
  Copy,
  Download,
  Edit3,
  Loader2,
  Lock,
  Mail,
  ShieldAlert,
  X,
  XCircle,
} from "lucide-react";

import { apiDownloadBlob, apiFetch } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type {
  ApproveQuotationRequest,
  ApproveQuotationResponse,
  CaseDetailResponse,
  CreateQuotationRequest,
  EmailDraftItem,
  QuotationResponse,
  RejectQuotationRequest,
  SystemSettings,
  UpdateQuotationRequest,
} from "@/lib/types";
import {
  FULFILLMENT_BADGE_META,
  QUOTATION_STATUS_META,
  formatApiError,
  formatDateOnly,
  formatDateTime,
  formatPercent,
  formatUsd,
  getQuotationId,
  getQuotationItemLineTotal,
  getQuotationMarkup,
  getQuotationMinMargin,
} from "./helpers";

interface QuotationTabProps {
  caseData: CaseDetailResponse;
  onRefresh: () => Promise<void>;
  onSwitchTab?: (tab: "po-invoice" | "overview") => void;
}

export function QuotationTab({
  caseData,
  onRefresh,
  onSwitchTab,
}: QuotationTabProps) {
  const { isManager } = useAuth();
  const isTerminal =
    caseData.status === "INVOICED" || caseData.status === "CANCELLED";

  // Sort quotations newest version first
  const sortedQuotations = useMemo(
    () => [...caseData.quotations].sort((a, b) => b.version - a.version),
    [caseData.quotations],
  );

  const [selectedQuotationId, setSelectedQuotationId] = useState<number | null>(
    null,
  );

  // Default to latest active/highest version
  useEffect(() => {
    if (sortedQuotations.length === 0) {
      setSelectedQuotationId(null);
      return;
    }
    setSelectedQuotationId((prev) => {
      if (prev && sortedQuotations.some((q) => getQuotationId(q) === prev)) {
        return prev;
      }
      const preferred =
        sortedQuotations.find((q) => q.status === "APPROVED") ??
        sortedQuotations.find((q) => q.status === "PENDING_APPROVAL") ??
        sortedQuotations[0];
      return getQuotationId(preferred);
    });
  }, [sortedQuotations]);

  const activeQuotation: QuotationResponse | null = useMemo(() => {
    if (!selectedQuotationId) return sortedQuotations[0] ?? null;
    return (
      sortedQuotations.find(
        (q) => getQuotationId(q) === selectedQuotationId,
      ) ??
      sortedQuotations[0] ??
      null
    );
  }, [sortedQuotations, selectedQuotationId]);

  // Dynamic policy defaults from GET /api/v1/settings
  const [policyDefaultMarkup, setPolicyDefaultMarkup] = useState("25.00");
  const [policyMinMargin, setPolicyMinMargin] = useState("15.00");
  const [policyValidityDays, setPolicyValidityDays] = useState(30);

  // Create Quotation form state
  const [markupRate, setMarkupRate] = useState("25.00");
  const [paymentTerms, setPaymentTerms] = useState(
    caseData.customer_payment_terms || "T/T 30 days",
  );
  const [validityDays, setValidityDays] = useState("30");
  const [creatingQuotation, setCreatingQuotation] = useState(false);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [downloadingPdf, setDownloadingPdf] = useState(false);

  // Edit (new version) modal state
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [editMarkupRate, setEditMarkupRate] = useState("25.00");
  const [editIncoterms, setEditIncoterms] = useState("");
  const [editPol, setEditPol] = useState("");
  const [editPod, setEditPod] = useState("");
  const [editSurchargeAmount, setEditSurchargeAmount] = useState("0.00");
  const [editSurchargeNote, setEditSurchargeNote] = useState("");
  const [editSurchargeConfirmed, setEditSurchargeConfirmed] = useState(false);
  const [editPaymentTerms, setEditPaymentTerms] = useState("");
  const [editValidityDays, setEditValidityDays] = useState("30");
  const [submittingEdit, setSubmittingEdit] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);

  // Approve modal state
  const [approveModalOpen, setApproveModalOpen] = useState(false);
  const [approvalComment, setApprovalComment] = useState("");
  const [generateReplyDraft, setGenerateReplyDraft] = useState(true);
  const [submittingApprove, setSubmittingApprove] = useState(false);
  const [approveError, setApproveError] = useState<string | null>(null);

  // Reject modal state
  const [rejectModalOpen, setRejectModalOpen] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  const [cancelCaseOnReject, setCancelCaseOnReject] = useState(false);
  const [submittingReject, setSubmittingReject] = useState(false);
  const [rejectError, setRejectError] = useState<string | null>(null);

  // Reply email copy state
  const [copiedDraftId, setCopiedDraftId] = useState<number | null>(null);

  useEffect(() => {
    let active = true;
    async function loadPolicyDefaults() {
      try {
        const settings = await apiFetch<SystemSettings>("/api/v1/settings");
        if (!active) return;
        if (
          settings.default_markup_rate !== undefined &&
          settings.default_markup_rate !== null
        ) {
          const markupStr = String(settings.default_markup_rate);
          setPolicyDefaultMarkup(markupStr);
          setMarkupRate(markupStr);
        }
        if (
          settings.min_gross_margin_rate !== undefined &&
          settings.min_gross_margin_rate !== null
        ) {
          setPolicyMinMargin(String(settings.min_gross_margin_rate));
        }
        if (
          settings.quotation_validity_days !== undefined &&
          settings.quotation_validity_days !== null &&
          Number(settings.quotation_validity_days) > 0
        ) {
          const days = Number(settings.quotation_validity_days);
          setPolicyValidityDays(days);
          setValidityDays(String(days));
        }
      } catch {
        // Gracefully keep fallback defaults ("25.00" / "15.00" / 30)
      }
    }
    void loadPolicyDefaults();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    setPaymentTerms(caseData.customer_payment_terms || "T/T 30 days");
  }, [caseData.customer_payment_terms]);

  async function handleCreateQuotation(e: FormEvent) {
    e.preventDefault();
    setCreatingQuotation(true);
    setActionError(null);
    setActionMessage(null);
    try {
      const payload: CreateQuotationRequest = {
        case_id: caseData.id,
        markup_rate: markupRate.trim() || policyDefaultMarkup,
        incoterms: caseData.incoterms,
        port_of_loading: caseData.port_of_loading,
        port_of_discharge: caseData.port_of_discharge,
        surcharge_amount: caseData.surcharge_amount || "0.00",
        surcharge_note: caseData.surcharge_note,
        surcharge_confirmed: caseData.surcharge_confirmed,
        payment_terms: paymentTerms.trim() || "T/T 30 days",
        validity_days: Number(validityDays) || policyValidityDays,
      };
      const created = await apiFetch<QuotationResponse>("/api/v1/quotations", {
        method: "POST",
        body: payload,
      });
      await onRefresh();
      setSelectedQuotationId(getQuotationId(created));
      setActionMessage(
        `견적서 ${created.quotation_no} (v${created.version})가 결정론적 Decimal 계산으로 생성되었습니다.`,
      );
    } catch (err) {
      setActionError(formatApiError(err, "견적서 생성에 실패했습니다."));
    } finally {
      setCreatingQuotation(false);
    }
  }

  function openEditModal(q: QuotationResponse) {
    setEditMarkupRate(getQuotationMarkup(q));
    setEditIncoterms(q.incoterms);
    setEditPol(q.port_of_loading);
    setEditPod(q.port_of_discharge || "");
    setEditSurchargeAmount(q.surcharge_amount || "0.00");
    setEditSurchargeNote(q.surcharge_note || "");
    setEditSurchargeConfirmed(q.surcharge_confirmed);
    setEditPaymentTerms(q.payment_terms);
    setEditValidityDays(String(q.validity_days ?? 30));
    setEditError(null);
    setEditModalOpen(true);
  }

  async function handleSubmitEdit(e: FormEvent) {
    e.preventDefault();
    if (!activeQuotation) return;
    setSubmittingEdit(true);
    setEditError(null);
    try {
      const qid = getQuotationId(activeQuotation);
      const payload: UpdateQuotationRequest = {
        markup_rate: editMarkupRate.trim() || undefined,
        incoterms: editIncoterms.trim() || undefined,
        port_of_loading: editPol.trim() || undefined,
        port_of_discharge: editPod.trim() || null,
        surcharge_amount: editSurchargeAmount.trim() || "0.00",
        surcharge_note: editSurchargeNote.trim() || null,
        surcharge_confirmed: editSurchargeConfirmed,
        payment_terms: editPaymentTerms.trim() || undefined,
        validity_days: Number(editValidityDays) || 30,
      };
      const updated = await apiFetch<QuotationResponse>(
        `/api/v1/quotations/${qid}`,
        {
          method: "PATCH",
          body: payload,
        },
      );
      setEditModalOpen(false);
      await onRefresh();
      setSelectedQuotationId(getQuotationId(updated));
      setActionMessage(
        `새 버전 v${updated.version} (${updated.quotation_no})이 생성되었습니다. 이전 버전은 SUPERSEDED 처리되었습니다.`,
      );
    } catch (err) {
      setEditError(formatApiError(err, "견적서 새 버전 생성에 실패했습니다."));
    } finally {
      setSubmittingEdit(false);
    }
  }

  async function handleSubmitApprove(e: FormEvent) {
    e.preventDefault();
    if (!activeQuotation) return;
    if (activeQuotation.is_below_min_margin && !approvalComment.trim()) {
      setApproveError(
        "최저 마진 미달 예외 승인 시 승인 사유 코멘트를 반드시 입력해 주세요.",
      );
      return;
    }
    setSubmittingApprove(true);
    setApproveError(null);
    try {
      const qid = getQuotationId(activeQuotation);
      const payload: ApproveQuotationRequest = {
        approval_comment: approvalComment.trim() || undefined,
        generate_reply_email_draft: generateReplyDraft,
      };
      const res = await apiFetch<ApproveQuotationResponse>(
        `/api/v1/quotations/${qid}/approve`,
        {
          method: "POST",
          body: payload,
        },
      );
      setApproveModalOpen(false);
      setApprovalComment("");
      setActionMessage(
        `견적서 ${res.quotation_no} v${res.version} 승인 완료 (${res.approved_role}). 거래 건 상태가 APPROVED로 전이되었습니다.`,
      );
      await onRefresh();
    } catch (err) {
      setApproveError(formatApiError(err, "견적 승인에 실패했습니다."));
    } finally {
      setSubmittingApprove(false);
    }
  }

  async function handleSubmitReject(e: FormEvent) {
    e.preventDefault();
    if (!activeQuotation) return;
    if (!rejectReason.trim()) {
      setRejectError("반려 사유를 입력해 주세요.");
      return;
    }
    setSubmittingReject(true);
    setRejectError(null);
    try {
      const qid = getQuotationId(activeQuotation);
      const payload: RejectQuotationRequest = {
        reject_reason: rejectReason.trim(),
        cancel_case: cancelCaseOnReject,
      };
      await apiFetch(`/api/v1/quotations/${qid}/reject`, {
        method: "POST",
        body: payload,
      });
      setRejectModalOpen(false);
      setRejectReason("");
      setCancelCaseOnReject(false);
      setActionMessage(
        cancelCaseOnReject
          ? "견적이 반려되고 거래 건이 종료(CANCELLED)되었습니다."
          : "견적이 반려되었습니다. '수정 (새 버전 생성)'으로 마크업·조건을 조정하여 새 버전을 생성할 수 있습니다.",
      );
      await onRefresh();
    } catch (err) {
      setRejectError(formatApiError(err, "견적 반려에 실패했습니다."));
    } finally {
      setSubmittingReject(false);
    }
  }

  async function handleDownloadPdf(q: QuotationResponse) {
    setDownloadingPdf(true);
    setActionError(null);
    try {
      const qid = getQuotationId(q);
      await apiDownloadBlob(
        `/api/v1/quotations/${qid}/pdf`,
        `${q.quotation_no}_v${q.version}.pdf`,
      );
    } catch (err) {
      setActionError(formatApiError(err, "견적서 PDF 다운로드에 실패했습니다."));
    } finally {
      setDownloadingPdf(false);
    }
  }

  async function handleCopyReplyDraft(draft: EmailDraftItem) {
    try {
      await navigator.clipboard.writeText(
        `Subject: ${draft.subject}\n\n${draft.body}`,
      );
      setCopiedDraftId(draft.id);
      window.setTimeout(() => {
        setCopiedDraftId((prev) => (prev === draft.id ? null : prev));
      }, 2000);
    } catch {
      setActionError("클립보드 복사에 실패했습니다.");
    }
  }

  const replyDrafts = caseData.email_drafts.filter(
    (d) => d.draft_type === "CUSTOMER_QUOTATION_REPLY",
  );

  // Guard checks on activeQuotation
  const canEditActive =
    !!activeQuotation &&
    !isTerminal &&
    (activeQuotation.status === "DRAFT" ||
      activeQuotation.status === "PENDING_APPROVAL" ||
      activeQuotation.status === "REJECTED");

  const isApprovableStatus =
    !!activeQuotation &&
    !isTerminal &&
    (activeQuotation.status === "PENDING_APPROVAL" ||
      activeQuotation.status === "DRAFT");

  const blockedByLowMargin =
    !!activeQuotation?.is_below_min_margin && !isManager;

  const blockedByUnconfirmedSurcharge =
    !!activeQuotation &&
    activeQuotation.requires_manual_surcharge &&
    !activeQuotation.surcharge_confirmed;

  const canClickApprove =
    isApprovableStatus && !blockedByLowMargin && !blockedByUnconfirmedSurcharge;

  const approveTooltip = !isApprovableStatus
    ? "승인 대기(PENDING_APPROVAL) 상태의 견적서만 승인할 수 있습니다."
    : blockedByLowMargin
      ? "최저 마진(15%) 미달: MANAGER 예외 승인 필요"
      : blockedByUnconfirmedSurcharge
        ? "CIF 등 수동 부대비용(surcharge_confirmed)을 먼저 확정해 주세요."
        : "견적서 승인 (Human Only)";

  return (
    <div className="space-y-6">
      {/* 1. Create Quotation Bar (when none yet or user wants initial draft) */}
      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div>
            <h3 className="text-sm font-bold text-slate-900">
              견적서 생성 (결정론적 Python Decimal 계산)
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              확정 원가(`INVENTORY` 평균단가 / `PROCUREMENT` 선정 공급업체
              단가)에 마크업률을 적용해 서버에서 결정론적으로 산출합니다.
            </p>
          </div>
          <span className="rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-[11px] font-semibold text-indigo-700">
            기본 마크업 {formatPercent(policyDefaultMarkup)} · 최저 매출총이익률{" "}
            {formatPercent(policyMinMargin)}
          </span>
        </div>

        <form onSubmit={handleCreateQuotation} className="mt-4">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
            <div>
              <label className="block text-[11px] font-semibold text-slate-700">
                마크업률 (Markup %, 기본 {formatPercent(policyDefaultMarkup)})
              </label>
              <input
                type="text"
                inputMode="decimal"
                value={markupRate}
                onChange={(e) => setMarkupRate(e.target.value)}
                disabled={isTerminal}
                placeholder={policyDefaultMarkup}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none disabled:bg-slate-100"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-700">
                결제 조건 (Payment Terms)
              </label>
              <input
                type="text"
                value={paymentTerms}
                onChange={(e) => setPaymentTerms(e.target.value)}
                disabled={isTerminal}
                placeholder="T/T 30 days"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none disabled:bg-slate-100"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-700">
                견적 유효기간 (Validity Days)
              </label>
              <input
                type="number"
                min={1}
                value={validityDays}
                onChange={(e) => setValidityDays(e.target.value)}
                disabled={isTerminal}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none disabled:bg-slate-100"
              />
            </div>
            <div className="flex items-end">
              <button
                type="submit"
                disabled={creatingQuotation || isTerminal}
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {creatingQuotation ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Calculator className="h-3.5 w-3.5" />
                )}
                견적서 생성
              </button>
            </div>
          </div>
          <div className="mt-2 text-[11px] text-slate-500">
            적용 예정 거래 조건: <strong>{caseData.incoterms}</strong> (POL:{" "}
            {caseData.port_of_loading}
            {caseData.port_of_discharge
              ? ` → POD: ${caseData.port_of_discharge}`
              : ""}
            ) · 부대비용: {formatUsd(caseData.surcharge_amount)}
            {caseData.requires_manual_surcharge && !caseData.surcharge_confirmed
              ? " (미확정)"
              : ""}
          </div>
        </form>
      </section>

      {actionMessage && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs text-emerald-900">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{actionMessage}</span>
          </div>
          {caseData.status === "APPROVED" && onSwitchTab && (
            <button
              type="button"
              onClick={() => onSwitchTab("po-invoice")}
              className="rounded-md border border-emerald-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-100"
            >
              PO &amp; Invoice 탭에서 수주 확정 →
            </button>
          )}
        </div>
      )}
      {actionError && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{actionError}</span>
        </div>
      )}

      {/* 2. Version Switcher + Active Quotation Detail */}
      {sortedQuotations.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-6 py-10 text-center text-xs text-slate-500">
          아직 생성된 견적서가 없습니다. 가용재고 확인(및 조달 품목 공급업체
          선정) 후 상단에서 견적서를 생성해 주세요.
        </div>
      ) : (
        activeQuotation && (
          <section className="rounded-xl border border-slate-200 bg-white p-5 space-y-5">
            {/* Version Switcher */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-bold text-slate-700">
                  견적 버전:
                </span>
                {sortedQuotations.map((q) => {
                  const qid = getQuotationId(q);
                  const selected = qid === getQuotationId(activeQuotation);
                  const statusMeta =
                    QUOTATION_STATUS_META[q.status] ??
                    QUOTATION_STATUS_META.DRAFT;
                  return (
                    <button
                      key={qid}
                      type="button"
                      onClick={() => setSelectedQuotationId(qid)}
                      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold transition ${
                        selected
                          ? "border-sky-600 bg-sky-50 text-sky-900 ring-1 ring-sky-200"
                          : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                      }`}
                    >
                      <span className="font-mono">
                        {q.quotation_no} v{q.version}
                      </span>
                      <span
                        className={`rounded-full border px-1.5 py-0.2 text-[10px] ${statusMeta.className}`}
                      >
                        {q.status}
                      </span>
                      {q.is_below_min_margin && (
                        <span className="h-2 w-2 rounded-full bg-rose-500" />
                      )}
                    </button>
                  );
                })}
              </div>

              {/* Action Buttons */}
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={!canEditActive}
                  onClick={() => openEditModal(activeQuotation)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <Edit3 className="h-3.5 w-3.5" />
                  수정 (새 버전 생성)
                </button>

                <button
                  type="button"
                  disabled={!canClickApprove}
                  title={approveTooltip}
                  onClick={() => {
                    setApproveError(null);
                    setApprovalComment("");
                    setGenerateReplyDraft(true);
                    setApproveModalOpen(true);
                  }}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                    canClickApprove
                      ? activeQuotation.is_below_min_margin
                        ? "bg-amber-600 text-white hover:bg-amber-700"
                        : "bg-emerald-600 text-white hover:bg-emerald-700"
                      : "cursor-not-allowed border border-slate-200 bg-slate-100 text-slate-400"
                  }`}
                >
                  {blockedByLowMargin ? (
                    <Lock className="h-3.5 w-3.5" />
                  ) : (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  )}
                  {activeQuotation.is_below_min_margin && isManager
                    ? "MANAGER 예외 승인"
                    : "견적 승인"}
                </button>

                <button
                  type="button"
                  disabled={!isApprovableStatus}
                  onClick={() => {
                    setRejectError(null);
                    setRejectReason("");
                    setCancelCaseOnReject(false);
                    setRejectModalOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-700 transition hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <XCircle className="h-3.5 w-3.5" />
                  견적 반려
                </button>

                <button
                  type="button"
                  disabled={downloadingPdf}
                  onClick={() => handleDownloadPdf(activeQuotation)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50"
                >
                  {downloadingPdf ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Download className="h-3.5 w-3.5" />
                  )}
                  견적서 PDF 다운로드
                </button>
              </div>
            </div>

            {/* Alert Banners */}
            {activeQuotation.is_below_min_margin && (
              <div className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-rose-300 bg-rose-50 px-4 py-3 text-xs text-rose-900">
                <div className="flex items-start gap-2.5">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                  <div>
                    <p className="font-bold">
                      최저 매출총이익률({getQuotationMinMargin(activeQuotation)}
                      %) 미달 — MANAGER 예외 승인 필수
                    </p>
                    <p className="mt-0.5 text-rose-800">
                      현재 매출총이익률은{" "}
                      <strong>
                        {formatPercent(activeQuotation.gross_margin_rate)}
                      </strong>{" "}
                      (마크업 {formatPercent(getQuotationMarkup(activeQuotation))}
                      )입니다.{" "}
                      {isManager
                        ? "MANAGER 권한으로 예외 승인 코멘트를 입력해 승인하거나, '수정 (새 버전 생성)'으로 마크업률을 상향할 수 있습니다."
                        : "STAFF 계정은 승인할 수 없습니다. MANAGER에게 예외 승인을 요청하거나 마크업률을 수정해 주세요."}
                    </p>
                  </div>
                </div>
              </div>
            )}

            {blockedByUnconfirmedSurcharge && (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-900">
                <div className="flex items-start gap-2.5">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                  <div>
                    <p className="font-bold">
                      CIF 수동 부대비용 미확정 — 승인 차단
                    </p>
                    <p className="mt-0.5 text-amber-800">
                      현재 견적서(v{activeQuotation.version})에서 부대비용 금액을
                      입력하고 확정(`surcharge_confirmed`)하여 새 버전(v
                      {activeQuotation.version + 1})을 생성해야 승인이 가능합니다.
                    </p>
                  </div>
                </div>
                {canEditActive && (
                  <button
                    type="button"
                    onClick={() => openEditModal(activeQuotation)}
                    className="inline-flex items-center gap-1.5 rounded-md border border-amber-500 bg-amber-600 px-3 py-1.5 text-[11px] font-semibold text-white transition hover:bg-amber-700"
                  >
                    <Edit3 className="h-3.5 w-3.5" />
                    부대비용 확정 (v{activeQuotation.version + 1} 수정)
                  </button>
                )}
              </div>
            )}

            {/* Financial Summary Cards */}
            <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
              <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                <div className="text-[11px] font-medium text-slate-500">
                  Total Cost (원가)
                </div>
                <div className="mt-1 font-mono text-base font-bold text-slate-900">
                  {formatUsd(activeQuotation.total_cost)}
                </div>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                <div className="text-[11px] font-medium text-slate-500">
                  Total Sell (판매가)
                </div>
                <div className="mt-1 font-mono text-base font-bold text-slate-900">
                  {formatUsd(activeQuotation.total_sell)}
                </div>
                <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                  Markup {formatPercent(getQuotationMarkup(activeQuotation))}
                </div>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                <div className="text-[11px] font-medium text-slate-500">
                  Surcharge (부대비용)
                </div>
                <div className="mt-1 font-mono text-base font-bold text-slate-900">
                  {formatUsd(activeQuotation.surcharge_amount)}
                </div>
                <div className="mt-0.5 truncate text-[10px] text-slate-500">
                  {activeQuotation.surcharge_note ||
                    (activeQuotation.requires_manual_surcharge
                      ? activeQuotation.surcharge_confirmed
                        ? "확정 완료"
                        : "미확정"
                      : "FOB 없음")}
                </div>
              </div>
              <div className="rounded-lg border border-sky-200 bg-sky-50/70 p-3">
                <div className="text-[11px] font-semibold text-sky-700">
                  Grand Total (USD)
                </div>
                <div className="mt-1 font-mono text-base font-bold text-sky-950">
                  {formatUsd(activeQuotation.grand_total)}
                </div>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                <div className="text-[11px] font-medium text-slate-500">
                  Gross Profit (매출총이익)
                </div>
                <div className="mt-1 font-mono text-base font-bold text-emerald-700">
                  {formatUsd(activeQuotation.gross_profit)}
                </div>
              </div>
              <div
                className={`rounded-lg border p-3 ${
                  activeQuotation.is_below_min_margin
                    ? "border-rose-300 bg-rose-50"
                    : "border-emerald-200 bg-emerald-50/60"
                }`}
              >
                <div className="flex items-center justify-between text-[11px] font-semibold">
                  <span
                    className={
                      activeQuotation.is_below_min_margin
                        ? "text-rose-700"
                        : "text-emerald-700"
                    }
                  >
                    Gross Margin %
                  </span>
                  {activeQuotation.is_below_min_margin && (
                    <span className="rounded bg-rose-600 px-1.5 py-0.5 text-[9px] font-bold text-white">
                      미달
                    </span>
                  )}
                </div>
                <div
                  className={`mt-1 font-mono text-base font-bold ${
                    activeQuotation.is_below_min_margin
                      ? "text-rose-800"
                      : "text-emerald-900"
                  }`}
                >
                  {formatPercent(activeQuotation.gross_margin_rate)}
                </div>
                <div className="mt-0.5 text-[10px] text-slate-500">
                  기준 ≥ {getQuotationMinMargin(activeQuotation)}%
                </div>
              </div>
            </div>

            {/* Trade Metadata */}
            <div className="grid grid-cols-2 gap-3 rounded-lg border border-slate-200 bg-slate-50/50 p-3.5 text-xs md:grid-cols-4">
              <div>
                <span className="text-[11px] text-slate-500">Incoterms</span>
                <div className="font-semibold text-slate-900">
                  {activeQuotation.incoterms}
                </div>
              </div>
              <div>
                <span className="text-[11px] text-slate-500">
                  POL → POD
                </span>
                <div className="font-medium text-slate-800">
                  {activeQuotation.port_of_loading} →{" "}
                  {activeQuotation.port_of_discharge || "-"}
                </div>
              </div>
              <div>
                <span className="text-[11px] text-slate-500">
                  Payment Terms
                </span>
                <div className="font-medium text-slate-800">
                  {activeQuotation.payment_terms}
                </div>
              </div>
              <div>
                <span className="text-[11px] text-slate-500">
                  유효기간 / 납기
                </span>
                <div className="font-medium text-slate-800">
                  {activeQuotation.valid_until
                    ? `~ ${formatDateOnly(activeQuotation.valid_until)}`
                    : activeQuotation.validity_days
                      ? `${activeQuotation.validity_days}일`
                      : "-"}
                  {(activeQuotation.delivery_lead_time_text ||
                    activeQuotation.delivery_terms) && (
                    <div className="text-[11px] text-slate-500">
                      {activeQuotation.delivery_lead_time_text ||
                        activeQuotation.delivery_terms}
                    </div>
                  )}
                </div>
              </div>
            </div>

            {activeQuotation.approved_at && (
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50/70 px-3.5 py-2 text-xs text-emerald-900">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
                <span>
                  승인 완료 ({formatDateTime(activeQuotation.approved_at)})
                </span>
                {activeQuotation.approval_comment && (
                  <span className="text-emerald-800">
                    · 코멘트: {activeQuotation.approval_comment}
                  </span>
                )}
              </div>
            )}

            {/* Itemized Quotation Table */}
            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="bg-slate-50 font-semibold text-slate-600">
                  <tr>
                    <th className="px-3 py-2.5">Part Number</th>
                    <th className="px-3 py-2.5">Product Name</th>
                    <th className="px-3 py-2.5">HS Code</th>
                    <th className="px-3 py-2.5">Origin</th>
                    <th className="px-3 py-2.5">조달 구분</th>
                    <th className="px-3 py-2.5 text-right">Qty</th>
                    <th className="px-3 py-2.5 text-right">Unit Cost</th>
                    <th className="px-3 py-2.5 text-right">Unit Sell</th>
                    <th className="px-3 py-2.5 text-right">Line Total (USD)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {activeQuotation.items.map((item, idx) => {
                    const sourceMeta =
                      FULFILLMENT_BADGE_META[item.fulfillment_source] ??
                      FULFILLMENT_BADGE_META.PENDING;
                    return (
                      <tr
                        key={item.id ?? `${item.part_number}-${idx}`}
                        className="hover:bg-slate-50/60"
                      >
                        <td className="px-3 py-2.5 font-mono font-semibold text-slate-900">
                          {item.part_number}
                        </td>
                        <td className="px-3 py-2.5 text-slate-800">
                          {item.product_name}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-slate-700">
                          {item.hs_code}
                        </td>
                        <td className="px-3 py-2.5 text-slate-700">
                          {item.origin_country}
                        </td>
                        <td className="px-3 py-2.5">
                          <span
                            className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-semibold ${sourceMeta.className}`}
                          >
                            {item.fulfillment_source}
                          </span>
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono">
                          {item.quantity} {item.unit || "EA"}
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono text-slate-600">
                          {formatUsd(item.unit_cost)}
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono font-semibold text-slate-900">
                          {formatUsd(item.unit_sell_price)}
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono font-bold text-slate-900">
                          {formatUsd(getQuotationItemLineTotal(item))}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        )
      )}

      {/* Customer Reply Email Draft Preview (if generated on approval) */}
      {replyDrafts.length > 0 && (
        <section className="rounded-xl border border-slate-200 bg-white p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
            <h4 className="flex items-center gap-2 text-xs font-bold text-slate-900">
              <Mail className="h-4 w-4 text-sky-600" />
              고객 견적 회신 영문 이메일 초안 ({replyDrafts.length}건)
            </h4>
            <span className="text-[11px] text-slate-500">
              실제 외부 이메일 발송은 MVP 범위 제외입니다. 복사하여 발송해
              주세요.
            </span>
          </div>
          <div className="mt-3 space-y-3">
            {replyDrafts.map((draft) => (
              <div
                key={draft.id}
                className="rounded-lg border border-slate-200 bg-slate-50/50 p-3.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="text-xs font-semibold text-slate-900">
                    {draft.subject}
                  </div>
                  <button
                    type="button"
                    onClick={() => handleCopyReplyDraft(draft)}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-100"
                  >
                    {copiedDraftId === draft.id ? (
                      <>
                        <Check className="h-3 w-3 text-emerald-600" />
                        복사됨
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3" />
                        초안 복사
                      </>
                    )}
                  </button>
                </div>
                <pre className="mt-2 max-h-48 overflow-y-auto whitespace-pre-wrap rounded border border-slate-200 bg-white p-3 font-sans text-xs text-slate-700">
                  {draft.body}
                </pre>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Edit Quotation (Create New Version) Modal */}
      {editModalOpen && activeQuotation && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <div>
                <h4 className="text-sm font-bold text-slate-900">
                  견적서 수정 — 새 버전 (v{activeQuotation.version + 1}) 생성
                </h4>
                <p className="mt-0.5 text-xs text-slate-500">
                  기존 버전(v{activeQuotation.version})은 SUPERSEDED로 보존되고
                  새 버전이 결정론적으로 재계산됩니다.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setEditModalOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handleSubmitEdit} className="space-y-4 p-5">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    마크업률 (Markup %)
                  </label>
                  <input
                    type="text"
                    inputMode="decimal"
                    value={editMarkupRate}
                    onChange={(e) => setEditMarkupRate(e.target.value)}
                    required
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    유효기간 (일)
                  </label>
                  <input
                    type="number"
                    min={1}
                    value={editValidityDays}
                    onChange={(e) => setEditValidityDays(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Incoterms
                  </label>
                  <input
                    type="text"
                    value={editIncoterms}
                    onChange={(e) => setEditIncoterms(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    결제 조건
                  </label>
                  <input
                    type="text"
                    value={editPaymentTerms}
                    onChange={(e) => setEditPaymentTerms(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    선적항 (POL)
                  </label>
                  <input
                    type="text"
                    value={editPol}
                    onChange={(e) => setEditPol(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    도착항 (POD)
                  </label>
                  <input
                    type="text"
                    value={editPod}
                    onChange={(e) => setEditPod(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
              </div>

              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 space-y-3">
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-slate-700">
                      부대비용 (Surcharge USD)
                    </label>
                    <input
                      type="text"
                      inputMode="decimal"
                      value={editSurchargeAmount}
                      onChange={(e) => setEditSurchargeAmount(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-700">
                      부대비용 메모
                    </label>
                    <input
                      type="text"
                      value={editSurchargeNote}
                      onChange={(e) => setEditSurchargeNote(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                    />
                  </div>
                </div>
                <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
                  <input
                    type="checkbox"
                    checked={editSurchargeConfirmed}
                    onChange={(e) =>
                      setEditSurchargeConfirmed(e.target.checked)
                    }
                    className="h-4 w-4 rounded border-slate-300 text-sky-600"
                  />
                  부대비용 확정 완료 (`surcharge_confirmed`)
                </label>
              </div>

              {editError && (
                <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                  {editError}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setEditModalOpen(false)}
                  className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  취소
                </button>
                <button
                  type="submit"
                  disabled={submittingEdit}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  {submittingEdit && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  v{activeQuotation.version + 1} 재계산 생성
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Approve Quotation Modal */}
      {approveModalOpen && activeQuotation && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <h4 className="text-sm font-bold text-slate-900">
                {activeQuotation.is_below_min_margin
                  ? "MANAGER 저마진 예외 승인"
                  : "견적서 승인 확인"}
              </h4>
              <button
                type="button"
                onClick={() => setApproveModalOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handleSubmitApprove} className="space-y-4 p-5">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs space-y-1">
                <div className="flex justify-between">
                  <span className="text-slate-500">견적 번호</span>
                  <span className="font-mono font-bold text-slate-900">
                    {activeQuotation.quotation_no} (v{activeQuotation.version})
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">최종 합계 (USD)</span>
                  <span className="font-mono font-bold text-slate-900">
                    {formatUsd(activeQuotation.grand_total)}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">매출총이익률</span>
                  <span
                    className={`font-mono font-bold ${
                      activeQuotation.is_below_min_margin
                        ? "text-rose-700"
                        : "text-emerald-700"
                    }`}
                  >
                    {formatPercent(activeQuotation.gross_margin_rate)}
                  </span>
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700">
                  승인 코멘트{" "}
                  {activeQuotation.is_below_min_margin ? (
                    <span className="text-rose-600">(저마진 예외 승인 필수)</span>
                  ) : (
                    <span className="font-normal text-slate-400">(선택)</span>
                  )}
                </label>
                <textarea
                  rows={3}
                  value={approvalComment}
                  onChange={(e) => setApprovalComment(e.target.value)}
                  required={activeQuotation.is_below_min_margin}
                  placeholder={
                    activeQuotation.is_below_min_margin
                      ? "예: 전략 고객사 장기 계약 유치를 위한 부서장 예외 승인"
                      : "예: 단가, 마진 및 납기 조건 적정하여 승인"
                  }
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
                <input
                  type="checkbox"
                  checked={generateReplyDraft}
                  onChange={(e) => setGenerateReplyDraft(e.target.checked)}
                  className="h-4 w-4 rounded border-slate-300 text-sky-600"
                />
                승인과 함께 영문 고객 회신 이메일 초안 자동 생성
              </label>

              {approveError && (
                <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                  {approveError}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setApproveModalOpen(false)}
                  className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  취소
                </button>
                <button
                  type="submit"
                  disabled={submittingApprove}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                >
                  {submittingApprove && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  승인 확정
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Reject Quotation Modal */}
      {rejectModalOpen && activeQuotation && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <h4 className="text-sm font-bold text-slate-900">견적서 반려</h4>
              <button
                type="button"
                onClick={() => setRejectModalOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handleSubmitReject} className="space-y-4 p-5">
              <div>
                <label className="block text-xs font-semibold text-slate-700">
                  반려 사유 <span className="text-rose-600">*</span>
                </label>
                <textarea
                  rows={3}
                  required
                  value={rejectReason}
                  onChange={(e) => setRejectReason(e.target.value)}
                  placeholder="예: 마진율 조정 필요 / 고객사 요청 조건 재확인 필요"
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <label className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50/70 p-3 text-xs text-rose-900">
                <input
                  type="checkbox"
                  checked={cancelCaseOnReject}
                  onChange={(e) => setCancelCaseOnReject(e.target.checked)}
                  className="mt-0.5 h-4 w-4 rounded border-rose-300 text-rose-600"
                />
                <span>
                  <strong>거래 건 함께 종료 (CANCELLED)</strong>
                  <span className="block text-[11px] font-normal text-rose-700">
                    체크하지 않으면 거래 건은 승인 대기 상태를 유지하며 새
                    버전으로 수정할 수 있습니다.
                  </span>
                </span>
              </label>

              {rejectError && (
                <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                  {rejectError}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setRejectModalOpen(false)}
                  className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  취소
                </button>
                <button
                  type="submit"
                  disabled={submittingReject}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                >
                  {submittingReject && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  반려 실행
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
