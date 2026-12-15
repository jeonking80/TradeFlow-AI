"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  FileText,
  Info,
  Loader2,
  Mail,
  PackageCheck,
  Plus,
  Save,
  ShieldAlert,
} from "lucide-react";

import { apiDownloadBlob, apiFetch } from "@/lib/api";
import type {
  CaseDetailResponse,
  CreateEmailDraftRequest,
  EmailDraftItem,
  EmailDraftType,
  InventoryCheckResponse,
  UpdateCaseRequest,
} from "@/lib/types";
import {
  EMAIL_DRAFT_TYPE_LABEL,
  FULFILLMENT_BADGE_META,
  formatApiError,
  formatDateTime,
  formatUsd,
  getCaseItemDescription,
  getCaseItemId,
  getCaseItemPartNumber,
  getDocumentId,
  getDocumentName,
  getQuotationId,
  getSrfqId,
  isNonFobIncoterms,
} from "./helpers";

interface OverviewOcrTabProps {
  caseData: CaseDetailResponse;
  onRefresh: () => Promise<void>;
}

const DRAFT_TYPES: EmailDraftType[] = [
  "SUPPLIER_RFQ",
  "SUPPLIER_REMINDER",
  "CUSTOMER_QUOTATION_REPLY",
  "CLARIFICATION_REQUEST",
];

export function OverviewOcrTab({ caseData, onRefresh }: OverviewOcrTabProps) {
  const isTerminal =
    caseData.status === "INVOICED" || caseData.status === "CANCELLED";

  // Trade conditions edit form state
  const [incoterms, setIncoterms] = useState(caseData.incoterms || "FOB Busan");
  const [portOfLoading, setPortOfLoading] = useState(
    caseData.port_of_loading || "Busan, Republic of Korea",
  );
  const [portOfDischarge, setPortOfDischarge] = useState(
    caseData.port_of_discharge || "",
  );
  const [deliveryDays, setDeliveryDays] = useState(
    caseData.requested_delivery_days !== null &&
      caseData.requested_delivery_days !== undefined
      ? String(caseData.requested_delivery_days)
      : "",
  );
  const [deliveryText, setDeliveryText] = useState(
    caseData.requested_delivery_text || "",
  );
  const [surchargeAmount, setSurchargeAmount] = useState(
    caseData.surcharge_amount || "0.00",
  );
  const [surchargeNote, setSurchargeNote] = useState(
    caseData.surcharge_note || "",
  );
  const [surchargeConfirmed, setSurchargeConfirmed] = useState(
    caseData.surcharge_confirmed,
  );
  const [savingTerms, setSavingTerms] = useState(false);
  const [termsMessage, setTermsMessage] = useState<string | null>(null);
  const [termsError, setTermsError] = useState<string | null>(null);

  // Inventory check state
  const [checkingInventory, setCheckingInventory] = useState(false);
  const [inventoryResult, setInventoryResult] =
    useState<InventoryCheckResponse | null>(null);
  const [inventoryError, setInventoryError] = useState<string | null>(null);

  // Document download state
  const [downloadingDocId, setDownloadingDocId] = useState<number | null>(null);
  const [docError, setDocError] = useState<string | null>(null);

  // Email draft generator & copy state
  const [draftType, setDraftType] = useState<EmailDraftType>("SUPPLIER_RFQ");
  const [draftRecipientName, setDraftRecipientName] = useState("");
  const [draftRecipientEmail, setDraftRecipientEmail] = useState("");
  const [draftSrfqId, setDraftSrfqId] = useState<string>("");
  const [draftQuotationId, setDraftQuotationId] = useState<string>("");
  const [generatingDraft, setGeneratingDraft] = useState(false);
  const [draftError, setDraftError] = useState<string | null>(null);
  const [draftNotice, setDraftNotice] = useState<string | null>(null);
  const [copiedDraftId, setCopiedDraftId] = useState<number | null>(null);

  // Sync form when caseData refreshes
  useEffect(() => {
    setIncoterms(caseData.incoterms || "FOB Busan");
    setPortOfLoading(caseData.port_of_loading || "Busan, Republic of Korea");
    setPortOfDischarge(caseData.port_of_discharge || "");
    setDeliveryDays(
      caseData.requested_delivery_days !== null &&
        caseData.requested_delivery_days !== undefined
        ? String(caseData.requested_delivery_days)
        : "",
    );
    setDeliveryText(caseData.requested_delivery_text || "");
    setSurchargeAmount(caseData.surcharge_amount || "0.00");
    setSurchargeNote(caseData.surcharge_note || "");
    setSurchargeConfirmed(caseData.surcharge_confirmed);
  }, [caseData]);

  const showSurchargeAlert =
    (caseData.requires_manual_surcharge || isNonFobIncoterms(incoterms)) &&
    !surchargeConfirmed;

  async function handleSaveTradeTerms(e: FormEvent) {
    e.preventDefault();
    setSavingTerms(true);
    setTermsError(null);
    setTermsMessage(null);

    try {
      const payload: UpdateCaseRequest = {
        incoterms: incoterms.trim() || "FOB Busan",
        port_of_loading: portOfLoading.trim() || "Busan, Republic of Korea",
        port_of_discharge: portOfDischarge.trim() || null,
        requested_delivery_days:
          deliveryDays.trim() !== "" ? Number(deliveryDays) : null,
        requested_delivery_text: deliveryText.trim() || null,
        surcharge_amount: surchargeAmount.trim() || "0.00",
        surcharge_note: surchargeNote.trim() || null,
        surcharge_confirmed: surchargeConfirmed,
      };
      await apiFetch(`/api/v1/cases/${caseData.id}`, {
        method: "PATCH",
        body: payload,
      });
      await onRefresh();
      setTermsMessage("거래 조건 및 부대비용 설정이 저장되었습니다.");
    } catch (err) {
      setTermsError(formatApiError(err, "거래 조건 저장에 실패했습니다."));
    } finally {
      setSavingTerms(false);
    }
  }

  async function handleCheckInventory() {
    setCheckingInventory(true);
    setInventoryError(null);
    setInventoryResult(null);
    try {
      const res = await apiFetch<InventoryCheckResponse>(
        `/api/v1/cases/${caseData.id}/check-inventory`,
        { method: "POST" },
      );
      setInventoryResult(res);
      await onRefresh();
    } catch (err) {
      setInventoryError(
        formatApiError(err, "ERP 재고 조회에 실패했습니다."),
      );
    } finally {
      setCheckingInventory(false);
    }
  }

  async function handleDownloadDocument(docId: number, filename: string) {
    setDownloadingDocId(docId);
    setDocError(null);
    try {
      await apiDownloadBlob(`/api/v1/documents/${docId}/download`, filename);
    } catch (err) {
      setDocError(formatApiError(err, "문서 다운로드에 실패했습니다."));
    } finally {
      setDownloadingDocId(null);
    }
  }

  async function handleGenerateDraft(e: FormEvent) {
    e.preventDefault();
    setGeneratingDraft(true);
    setDraftError(null);
    setDraftNotice(null);
    try {
      const payload: CreateEmailDraftRequest = {
        draft_type: draftType,
      };
      if (draftRecipientName.trim()) {
        payload.recipient_name = draftRecipientName.trim();
      }
      if (draftRecipientEmail.trim()) {
        payload.recipient_email = draftRecipientEmail.trim();
      }
      if (
        (draftType === "SUPPLIER_RFQ" || draftType === "SUPPLIER_REMINDER") &&
        draftSrfqId
      ) {
        payload.srfq_id = Number(draftSrfqId);
      }
      if (draftType === "CUSTOMER_QUOTATION_REPLY" && draftQuotationId) {
        payload.quotation_id = Number(draftQuotationId);
      }
      await apiFetch<EmailDraftItem>(
        `/api/v1/cases/${caseData.id}/email-drafts`,
        {
          method: "POST",
          body: payload,
        },
      );
      setDraftRecipientName("");
      setDraftRecipientEmail("");
      setDraftNotice("영문 이메일 초안이 생성되었습니다.");
      await onRefresh();
    } catch (err) {
      setDraftError(formatApiError(err, "이메일 초안 생성에 실패했습니다."));
    } finally {
      setGeneratingDraft(false);
    }
  }

  async function handleCopyDraft(draft: EmailDraftItem) {
    const content = `Subject: ${draft.subject}\n\n${draft.body}`;
    try {
      await navigator.clipboard.writeText(content);
      setCopiedDraftId(draft.id);
      window.setTimeout(() => {
        setCopiedDraftId((prev) => (prev === draft.id ? null : prev));
      }, 2000);
    } catch {
      setDraftError("클립보드 복사에 실패했습니다. 텍스트를 직접 복사해 주세요.");
    }
  }

  const pendingClarifications = caseData.clarifications.filter(
    (c) => c.status === "PENDING",
  );

  return (
    <div className="space-y-6">
      {/* Pending Clarifications Banner (if any) */}
      {pendingClarifications.length > 0 && (
        <div className="rounded-xl border border-amber-300 bg-amber-50/90 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-2.5">
              <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" />
              <div>
                <h4 className="text-xs font-bold text-amber-950">
                  미해결 담당자 확인 요청 ({pendingClarifications.length}건)
                </h4>
                <ul className="mt-1.5 space-y-1 text-xs text-amber-900">
                  {pendingClarifications.map((c) => (
                    <li key={c.id} className="flex items-center gap-2">
                      <span className="rounded bg-amber-200/80 px-1.5 py-0.5 font-mono text-[10px] font-semibold">
                        {c.clarification_type}
                      </span>
                      <span>{c.question_text}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
            <Link
              href={`/agent?case_id=${caseData.id}`}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-400 bg-white px-3 py-1.5 text-xs font-semibold text-amber-900 transition hover:bg-amber-100"
            >
              AI 업무처리 화면에서 응답
              <ExternalLink className="h-3.5 w-3.5" />
            </Link>
          </div>
        </div>
      )}

      {/* 1. Trade Conditions & CIF Manual Surcharge Form */}
      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div>
            <h3 className="text-sm font-bold text-slate-900">
              거래 조건과 부대비용
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              인코텀즈, 선적/도착항, 요청 납기 및 CIF 운임·보험료 수동 부대비용을
              관리합니다.
            </p>
          </div>
          {caseData.customer_name && (
            <span className="rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-700">
              고객사: {caseData.customer_name}
              {caseData.customer_country ? ` (${caseData.customer_country})` : ""}
              {caseData.customer_payment_terms
                ? ` · 기본 결제: ${caseData.customer_payment_terms}`
                : ""}
            </span>
          )}
        </div>

        {showSurchargeAlert && (
          <div className="mt-4 flex items-start gap-2.5 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-3 text-xs text-amber-900">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
            <div>
              <p className="font-semibold">
                부대비용 직접 입력 필요
              </p>
              <p className="mt-0.5 text-amber-800">
                CIF 등 운임·보험료 발생 조건은 자동 계산되지 않습니다. 부대비용
                금액(USD)과 내역을 입력한 뒤 <strong>부대비용 확정</strong>을
                체크하고 저장해야 견적 승인이 가능합니다.
              </p>
            </div>
          </div>
        )}

        <form onSubmit={handleSaveTradeTerms} className="mt-4 space-y-4">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <div>
              <label className="block text-xs font-semibold text-slate-700">
                Incoterms
              </label>
              <input
                type="text"
                value={incoterms}
                onChange={(e) => setIncoterms(e.target.value)}
                disabled={isTerminal}
                placeholder="FOB Busan / CIF Singapore"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-50 disabled:text-slate-500"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-700">
                선적항
              </label>
              <input
                type="text"
                value={portOfLoading}
                onChange={(e) => setPortOfLoading(e.target.value)}
                disabled={isTerminal}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-50 disabled:text-slate-500"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-700">
                도착항
              </label>
              <input
                type="text"
                value={portOfDischarge}
                onChange={(e) => setPortOfDischarge(e.target.value)}
                disabled={isTerminal}
                placeholder="Singapore"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-50 disabled:text-slate-500"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <div>
              <label className="block text-xs font-semibold text-slate-700">
                요청 납기 (일)
              </label>
              <input
                type="number"
                min={1}
                value={deliveryDays}
                onChange={(e) => setDeliveryDays(e.target.value)}
                disabled={isTerminal}
                placeholder="42"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-50 disabled:text-slate-500"
              />
            </div>
            <div className="md:col-span-2">
              <label className="block text-xs font-semibold text-slate-700">
                고객이 적은 납기 표현
              </label>
              <input
                type="text"
                value={deliveryText}
                onChange={(e) => setDeliveryText(e.target.value)}
                disabled={isTerminal}
                placeholder="within 6 weeks after order"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-50 disabled:text-slate-500"
              />
            </div>
          </div>

          {/* CIF Surcharge Controls */}
          <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-4">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
              <div>
                <label className="block text-xs font-semibold text-slate-700">
                  부대비용 금액 (USD)
                </label>
                <input
                  type="text"
                  inputMode="decimal"
                  value={surchargeAmount}
                  onChange={(e) => setSurchargeAmount(e.target.value)}
                  disabled={isTerminal}
                  placeholder="0.00"
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-100"
                />
              </div>
              <div className="md:col-span-2">
                <label className="block text-xs font-semibold text-slate-700">
                  부대비용 산출 근거
                </label>
                <input
                  type="text"
                  value={surchargeNote}
                  onChange={(e) => setSurchargeNote(e.target.value)}
                  disabled={isTerminal}
                  placeholder="예: Busan-Singapore 해상 운임 $320 + 적하보험 $80"
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-100"
                />
              </div>
            </div>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
              <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
                <input
                  type="checkbox"
                  checked={surchargeConfirmed}
                  onChange={(e) => setSurchargeConfirmed(e.target.checked)}
                  disabled={isTerminal}
                  className="h-4 w-4 rounded border-slate-300 text-sky-600 focus:ring-sky-500"
                />
                <span>
                  부대비용을 확정합니다
                </span>
              </label>
              <button
                type="submit"
                disabled={savingTerms || isTerminal}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {savingTerms ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Save className="h-3.5 w-3.5" />
                )}
                거래 조건 저장
              </button>
            </div>
          </div>

          {termsMessage && (
            <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{termsMessage}</span>
            </div>
          )}
          {termsError && (
            <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{termsError}</span>
            </div>
          )}
        </form>
      </section>

      {/* 2. Line Items & Mock ERP Inventory Check */}
      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
          <div>
            <h3 className="text-sm font-bold text-slate-900">
              요청 품목과 재고 ({caseData.items.length}건)
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              품목별로 재고가 요청 수량 이상이면 <strong>재고 출고</strong>,
              부족하면 부분 출고 없이 전량 <strong>조달</strong>로 분류합니다.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span
              title="부분 출고 불가: 가용재고가 요청수량보다 부족하면 전량 조달 대상으로 판정됩니다."
              className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-600"
            >
              <Info className="h-3 w-3 text-slate-400" />
              부분 출고 불가
            </span>
            <button
              type="button"
              onClick={handleCheckInventory}
              disabled={checkingInventory || isTerminal || caseData.items.length === 0}
              className="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-sky-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {checkingInventory ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <PackageCheck className="h-3.5 w-3.5" />
              )}
              ERP 재고 조회
            </button>
          </div>
        </div>

        {inventoryResult && (
          <div
            className={`mt-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3.5 py-2.5 text-xs ${
              inventoryResult.all_items_in_stock
                ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                : "border-amber-200 bg-amber-50 text-amber-900"
            }`}
          >
            <div className="flex items-center gap-2 font-medium">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>
                재고 조회 완료 · 재고 출고{" "}
                <strong>{inventoryResult.inventory_item_count}건</strong> · 조달
                필요{" "}
                <strong>{inventoryResult.procurement_item_count}건</strong>
                {inventoryResult.all_items_in_stock
                  ? " (전 품목 재고 충족: 바로 견적 생성 가능)"
                  : " (부족 품목 존재: 공급업체 견적 탭에서 견적 요청 필요)"}
              </span>
            </div>
          </div>
        )}

        {inventoryError && (
          <div className="mt-4 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{inventoryError}</span>
          </div>
        )}

        <div className="mt-4 overflow-x-auto rounded-lg border border-slate-200">
          <table className="whitespace-nowrap min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead className="bg-slate-50 font-semibold text-slate-600">
              <tr>
                <th className="px-3 py-2.5">#</th>
                <th className="px-3 py-2.5">품번</th>
                <th className="px-3 py-2.5">품목명 / 설명</th>
                <th className="px-3 py-2.5">HS 코드</th>
                <th className="px-3 py-2.5">원산지</th>
                <th className="px-3 py-2.5 text-right">요청수량</th>
                <th className="px-3 py-2.5 text-right">ERP 가용재고</th>
                <th className="px-3 py-2.5">조달 구분</th>
                <th className="px-3 py-2.5 text-right">확정 원가 (USD)</th>
                <th className="px-3 py-2.5">선정 공급업체</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {caseData.items.length === 0 ? (
                <tr>
                  <td
                    colSpan={10}
                    className="px-4 py-8 text-center text-xs text-slate-500"
                  >
                    등록된 요청 품목이 없습니다.
                  </td>
                </tr>
              ) : (
                caseData.items.map((item) => {
                  const sourceMeta =
                    FULFILLMENT_BADGE_META[item.fulfillment_source] ??
                    FULFILLMENT_BADGE_META.PENDING;
                  const partNo = getCaseItemPartNumber(item);
                  const matchedPartNo =
                    item.matched_part_number || item.part_number;
                  return (
                    <tr
                      key={getCaseItemId(item) || item.line_no}
                      className="hover:bg-slate-50/70"
                    >
                      <td className="px-3 py-2.5 font-mono text-slate-500">
                        {item.line_no}
                      </td>
                      <td className="px-3 py-2.5 font-mono font-semibold text-slate-900">
                        {partNo || (
                          <span className="text-amber-600">미매핑</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-slate-800">
                        <div>{getCaseItemDescription(item)}</div>
                        {item.raw_part_number &&
                          matchedPartNo &&
                          item.raw_part_number !== matchedPartNo && (
                            <div className="text-[11px] text-slate-400">
                              원문 표기: {item.raw_part_number}
                            </div>
                          )}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-slate-700">
                        {item.hs_code || "-"}
                      </td>
                      <td className="px-3 py-2.5 text-slate-700">
                        {item.origin_country || "-"}
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono font-semibold text-slate-900">
                        {item.quantity} {item.unit || "EA"}
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono text-slate-700">
                        {item.erp_available_qty !== null &&
                        item.erp_available_qty !== undefined
                          ? `${item.erp_available_qty} ${item.unit || "EA"}`
                          : "-"}
                      </td>
                      <td className="px-3 py-2.5">
                        <span
                          className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${sourceMeta.className}`}
                        >
                          {sourceMeta.label}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono font-medium text-slate-900">
                        {formatUsd(item.confirmed_unit_cost)}
                      </td>
                      <td className="px-3 py-2.5 text-slate-700">
                        {item.selected_supplier_name ? (
                          <div>
                            <div className="font-medium text-slate-800">
                              {item.selected_supplier_name}
                            </div>
                            {item.selected_erp_supplier_code && (
                              <div className="font-mono text-[10px] text-slate-400">
                                {item.selected_erp_supplier_code}
                              </div>
                            )}
                          </div>
                        ) : item.selected_erp_supplier_code ? (
                          <span className="font-mono">
                            {item.selected_erp_supplier_code}
                          </span>
                        ) : item.fulfillment_source === "INVENTORY" ? (
                          <span className="text-emerald-700">사내 재고</span>
                        ) : (
                          <span className="text-slate-400">-</span>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* 3. Linked Uploaded Documents */}
      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div>
            <h3 className="text-sm font-bold text-slate-900">
              연결된 업로드 문서 ({caseData.documents.length}건)
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              AI가 내용을 읽어 낸 원본 문서와 검토 상태입니다.
            </p>
          </div>
          <Link
            href="/documents"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
          >
            문서 화면에서 보기
            <ExternalLink className="h-3.5 w-3.5" />
          </Link>
        </div>

        {docError && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{docError}</span>
          </div>
        )}

        {caseData.documents.length === 0 ? (
          <div className="mt-4 rounded-lg border border-dashed border-slate-200 bg-slate-50/70 p-5 text-center text-xs text-slate-500">
            연결된 업로드 문서가 없습니다.{" "}
            <Link
              href="/documents"
              className="font-semibold text-sky-700 underline"
            >
              문서 관리
            </Link>
            에서 고객 RFQ 또는 공급업체 회신 PDF를 업로드할 수 있습니다.
          </div>
        ) : (
          <div className="mt-4 divide-y divide-slate-100 rounded-lg border border-slate-200">
            {caseData.documents.map((doc) => {
              const docId = getDocumentId(doc);
              const docName = getDocumentName(doc);
              return (
                <div
                  key={docId}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs"
                >
                  <div className="flex items-center gap-3">
                    <FileText className="h-4 w-4 shrink-0 text-sky-600" />
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-slate-900">
                          {docName}
                        </span>
                        <span className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] text-slate-700">
                          {{
                            CUSTOMER_RFQ: "고객 견적 요청서",
                            SUPPLIER_QUOTE: "공급업체 견적서",
                          }[doc.document_type as string] ?? doc.document_type}
                        </span>
                        {doc.extraction_method && (
                          <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] text-slate-500">
                            {{
                              PLAIN_TEXT: "텍스트",
                              PYMUPDF: "PDF 텍스트",
                              TESSERACT_OCR: "OCR 인식",
                              OPENPYXL: "엑셀",
                            }[doc.extraction_method as string] ??
                              doc.extraction_method}
                          </span>
                        )}
                        {doc.ocr_confidence !== null &&
                          doc.ocr_confidence !== undefined && (
                            <span
                              className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                                doc.is_uncertain
                                  ? "bg-amber-100 text-amber-800"
                                  : "bg-emerald-50 text-emerald-700"
                              }`}
                            >
                              OCR {doc.ocr_confidence}%
                            </span>
                          )}
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                            doc.review_status === "CONFIRMED"
                              ? "bg-emerald-50 text-emerald-700"
                              : "bg-amber-50 text-amber-800"
                          }`}
                        >
                          {doc.review_status === "CONFIRMED"
                            ? "검토 완료"
                            : "검토 필요"}
                        </span>
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-400">
                        업로드: {formatDateTime(doc.created_at)}
                      </div>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleDownloadDocument(docId, docName)}
                    disabled={downloadingDocId === docId}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
                  >
                    {downloadingDocId === docId ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Download className="h-3.5 w-3.5" />
                    )}
                    원본 다운로드
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* 4. English Email Drafts (Actual Sending Excluded from MVP) */}
      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div>
            <h3 className="flex items-center gap-2 text-sm font-bold text-slate-900">
              <Mail className="h-4 w-4 text-sky-600" />
              영문 이메일 초안 ({caseData.email_drafts.length}건)
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              이 시스템은 이메일을 직접 보내지 않습니다. 초안을 복사해 사용하는
              메일에서 보내 주세요.
            </p>
          </div>
          <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
            초안만 작성
          </span>
        </div>

        {/* Create Email Draft Form */}
        <form
          onSubmit={handleGenerateDraft}
          className="mt-4 rounded-lg border border-slate-200 bg-slate-50/70 p-4"
        >
          <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
            <div>
              <label className="block text-[11px] font-semibold text-slate-700">
                초안 유형
              </label>
              <select
                value={draftType}
                onChange={(e) => setDraftType(e.target.value as EmailDraftType)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
              >
                {DRAFT_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {EMAIL_DRAFT_TYPE_LABEL[t]}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-700">
                수신자명 (선택)
              </label>
              <input
                type="text"
                value={draftRecipientName}
                onChange={(e) => setDraftRecipientName(e.target.value)}
                placeholder="Procurement Team"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-700">
                수신자 이메일 (선택)
              </label>
              <input
                type="email"
                value={draftRecipientEmail}
                onChange={(e) => setDraftRecipientEmail(e.target.value)}
                placeholder="sales@partner.example"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
              />
            </div>
            <div className="flex items-end">
              {(draftType === "SUPPLIER_RFQ" ||
                draftType === "SUPPLIER_REMINDER") &&
              caseData.supplier_rfqs.length > 0 ? (
                <div className="w-full">
                  <label className="block text-[11px] font-semibold text-slate-700">
                    연결할 견적 요청서 (선택)
                  </label>
                  <select
                    value={draftSrfqId}
                    onChange={(e) => setDraftSrfqId(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  >
                    <option value="">자동 / 전체</option>
                    {caseData.supplier_rfqs.map((s) => (
                      <option key={getSrfqId(s)} value={String(getSrfqId(s))}>
                        {s.srfq_no} ({s.supplier_name})
                      </option>
                    ))}
                  </select>
                </div>
              ) : draftType === "CUSTOMER_QUOTATION_REPLY" &&
                caseData.quotations.length > 0 ? (
                <div className="w-full">
                  <label className="block text-[11px] font-semibold text-slate-700">
                    연결 견적서 (선택)
                  </label>
                  <select
                    value={draftQuotationId}
                    onChange={(e) => setDraftQuotationId(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  >
                    <option value="">최신 견적서</option>
                    {caseData.quotations.map((q) => (
                      <option
                        key={getQuotationId(q)}
                        value={String(getQuotationId(q))}
                      >
                        {q.quotation_no} v{q.version} ({q.status})
                      </option>
                    ))}
                  </select>
                </div>
              ) : null}
            </div>
          </div>
          <div className="mt-3 flex justify-end">
            <button
              type="submit"
              disabled={generatingDraft}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50"
            >
              {generatingDraft ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Plus className="h-3.5 w-3.5" />
              )}
              영문 이메일 초안 생성
            </button>
          </div>
        </form>

        {draftNotice && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{draftNotice}</span>
          </div>
        )}
        {draftError && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{draftError}</span>
          </div>
        )}

        {caseData.email_drafts.length === 0 ? (
          <div className="mt-4 rounded-lg border border-dashed border-slate-200 bg-slate-50/70 p-5 text-center text-xs text-slate-500">
            생성된 영문 이메일 초안이 없습니다. 위 양식에서 초안을 생성하거나
            견적 요청서를 만들거나 견적을 승인하면 자동 생성된 초안을 확인할 수 있습니다.
          </div>
        ) : (
          <div className="mt-4 space-y-3">
            {caseData.email_drafts.map((draft) => (
              <div
                key={draft.id}
                className="rounded-lg border border-slate-200 bg-slate-50/40 p-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded border border-sky-200 bg-sky-50 px-2 py-0.5 text-[10px] font-semibold text-sky-800">
                        {EMAIL_DRAFT_TYPE_LABEL[draft.draft_type] ?? draft.draft_type}
                      </span>
                      <span className="text-xs font-bold text-slate-900">
                        {draft.subject}
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-500">
                      To:{" "}
                      {draft.recipient_name || draft.recipient_email
                        ? `${draft.recipient_name || ""} ${
                            draft.recipient_email
                              ? `<${draft.recipient_email}>`
                              : ""
                          }`.trim()
                        : "지정 안 됨"}{" "}
                      · {formatDateTime(draft.created_at)}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleCopyDraft(draft)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-100"
                  >
                    {copiedDraftId === draft.id ? (
                      <>
                        <Check className="h-3.5 w-3.5 text-emerald-600" />
                        복사됨
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" />
                        복사
                      </>
                    )}
                  </button>
                </div>
                <pre className="mt-3 max-h-56 overflow-y-auto whitespace-pre-wrap rounded-md border border-slate-200 bg-white p-3 font-sans text-xs leading-relaxed text-slate-700">
                  {draft.body}
                </pre>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
