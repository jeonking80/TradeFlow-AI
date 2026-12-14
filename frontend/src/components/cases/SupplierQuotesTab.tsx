"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import {
  AlertCircle,
  AlertTriangle,
  Award,
  CheckCircle2,
  Clock,
  Download,
  ExternalLink,
  FilePlus2,
  Loader2,
  Scale,
  Send,
  Split,
  Upload,
} from "lucide-react";

import { apiDownloadBlob, apiFetch } from "@/lib/api";
import type {
  CaseDetailResponse,
  CreateSupplierRfqsRequest,
  CreateSupplierRfqsResponse,
  SelectSupplierQuoteRequest,
  SelectSupplierQuoteResponse,
  SelectionMode,
  SplitItemSelection,
  SupplierComparisonQuote,
  SupplierComparisonResponse,
  UpdateSupplierRfqRequest,
} from "@/lib/types";
import {
  SRFQ_STATUS_META,
  formatApiError,
  formatDateOnly,
  formatDateTime,
  formatUsd,
  getCaseItemDescription,
  getCaseItemId,
  getCaseItemPartNumber,
  getSrfqId,
  getSupplierQuoteId,
} from "./helpers";

interface SupplierQuotesTabProps {
  caseData: CaseDetailResponse;
  onRefresh: () => Promise<void>;
  onSwitchTab?: (tab: "quotation" | "overview") => void;
}

export function SupplierQuotesTab({
  caseData,
  onRefresh,
  onSwitchTab,
}: SupplierQuotesTabProps) {
  const isTerminal =
    caseData.status === "INVOICED" || caseData.status === "CANCELLED";

  // SRFQ creation state
  const [dueDate, setDueDate] = useState("");
  const [supplierCodesText, setSupplierCodesText] = useState("");
  const [srfqNotes, setSrfqNotes] = useState("");
  const [creatingSrfq, setCreatingSrfq] = useState(false);
  const [srfqMessage, setSrfqMessage] = useState<string | null>(null);
  const [srfqError, setSrfqError] = useState<string | null>(null);
  const [updatingSrfqId, setUpdatingSrfqId] = useState<number | null>(null);
  const [downloadingSrfqId, setDownloadingSrfqId] = useState<number | null>(
    null,
  );

  // Comparison state
  const [comparing, setComparing] = useState(false);
  const [comparison, setComparison] =
    useState<SupplierComparisonResponse | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);

  // Selection state
  const [selectionMode, setSelectionMode] = useState<SelectionMode>(
    caseData.selection_mode || "SINGLE",
  );
  const [selectedQuoteId, setSelectedQuoteId] = useState<number | null>(null);
  const [splitSelections, setSplitSelections] = useState<
    Record<number, number>
  >({});
  const [selectionReason, setSelectionReason] = useState("");
  const [submittingSelection, setSubmittingSelection] = useState(false);
  const [selectionMessage, setSelectionMessage] = useState<string | null>(null);
  const [selectionError, setSelectionError] = useState<string | null>(null);

  const procurementItems = useMemo(
    () =>
      caseData.items.filter((i) => i.fulfillment_source === "PROCUREMENT"),
    [caseData.items],
  );

  // Build normalized display quotes from latest comparison or caseData.supplier_quotes
  const displayQuotes: SupplierComparisonQuote[] = useMemo(() => {
    if (comparison && comparison.quotes.length > 0) {
      return [...comparison.quotes].sort(
        (a, b) => (a.rank ?? 999) - (b.rank ?? 999),
      );
    }
    return [...caseData.supplier_quotes]
      .sort((a, b) => {
        const ra = a.comparison_rank ?? a.rank ?? 999;
        const rb = b.comparison_rank ?? b.rank ?? 999;
        return ra - rb;
      })
      .map((sq) => {
        const quoteId = getSupplierQuoteId(sq);
        const mismatches =
          sq.origin_mismatches && sq.origin_mismatches.length > 0
            ? sq.origin_mismatches
            : sq.items
                .filter((it) => it.origin_mismatch_flag)
                .map((it) => ({
                  part_number: it.part_number || `Item #${it.case_item_id}`,
                  master_origin: it.master_origin ?? null,
                  quoted_origin: it.quoted_origin,
                }));
        return {
          supplier_quote_id: quoteId,
          erp_supplier_code: sq.erp_supplier_code,
          supplier_name: sq.supplier_name,
          total_cost: sq.total_cost ?? sq.total_amount ?? "0.00",
          lead_time_days: sq.lead_time_days,
          rank: sq.comparison_rank ?? sq.rank ?? null,
          is_recommended: sq.is_recommended,
          is_selected: sq.is_selected,
          is_complete: sq.is_complete,
          is_complete_quote: sq.is_complete_quote,
          origin_mismatches: mismatches,
          items: sq.items.map((it) => ({
            supplier_quote_item_id:
              it.supplier_quote_item_id ?? it.id ?? it.quote_item_id,
            case_item_id: it.case_item_id,
            quote_item_id:
              it.supplier_quote_item_id ?? it.id ?? it.quote_item_id,
            part_number: it.part_number || `Item #${it.case_item_id}`,
            quantity: it.quantity,
            unit_price: it.unit_price,
            line_total: it.line_total,
            quoted_origin: it.quoted_origin,
            master_origin: it.master_origin ?? null,
            origin_mismatch_flag: it.origin_mismatch_flag,
          })),
        };
      });
  }, [comparison, caseData.supplier_quotes]);

  // Pre-select recommended or already selected quote in SINGLE mode
  useEffect(() => {
    if (displayQuotes.length === 0) {
      setSelectedQuoteId(null);
      return;
    }
    const alreadySelected = caseData.supplier_quotes.find((q) => q.is_selected);
    if (alreadySelected) {
      setSelectedQuoteId(getSupplierQuoteId(alreadySelected));
      return;
    }
    const recommended = displayQuotes.find((q) => q.is_recommended);
    if (recommended) {
      setSelectedQuoteId(recommended.supplier_quote_id);
      return;
    }
    setSelectedQuoteId((prev) =>
      prev && displayQuotes.some((q) => q.supplier_quote_id === prev)
        ? prev
        : displayQuotes[0].supplier_quote_id,
    );
  }, [displayQuotes, caseData.supplier_quotes]);

  // Initialize SPLIT selections cleanly per procurement item
  useEffect(() => {
    if (caseData.supplier_quotes.length === 0) return;
    setSplitSelections((prev) => {
      const next = { ...prev };
      const targetItems =
        procurementItems.length > 0 ? procurementItems : caseData.items;
      for (const item of targetItems) {
        const cid = getCaseItemId(item);
        if (next[cid]) continue;
        for (const sq of caseData.supplier_quotes) {
          const match = sq.items.find((qi) => qi.case_item_id === cid);
          const quoteItemId =
            match?.supplier_quote_item_id ?? match?.id ?? match?.quote_item_id;
          if (quoteItemId) {
            next[cid] = quoteItemId;
            break;
          }
        }
      }
      return next;
    });
  }, [caseData.items, procurementItems, caseData.supplier_quotes]);

  async function handleCreateSrfqs(e: FormEvent) {
    e.preventDefault();
    setCreatingSrfq(true);
    setSrfqError(null);
    setSrfqMessage(null);
    try {
      const codes = supplierCodesText
        .split(",")
        .map((c) => c.trim())
        .filter(Boolean);
      const payload: CreateSupplierRfqsRequest = {};
      if (codes.length > 0) payload.supplier_codes = codes;
      if (dueDate) payload.due_date = dueDate;
      if (srfqNotes.trim()) payload.notes = srfqNotes.trim();

      const res = await apiFetch<CreateSupplierRfqsResponse>(
        `/api/v1/cases/${caseData.id}/supplier-rfqs`,
        {
          method: "POST",
          body: payload,
        },
      );
      setSrfqNotes("");
      setSupplierCodesText("");
      setSrfqMessage(
        `SRFQ 초안 ${res.created_srfqs.length}건 및 영문 요청 이메일 초안 ${res.email_draft_ids.length}건이 생성되었습니다.`,
      );
      await onRefresh();
    } catch (err) {
      setSrfqError(formatApiError(err, "SRFQ 초안 생성에 실패했습니다."));
    } finally {
      setCreatingSrfq(false);
    }
  }

  async function handleUpdateSrfqStatus(
    srfqId: number,
    status: "SENT_CONFIRMED" | "OVERDUE" | "CANCELLED",
  ) {
    setUpdatingSrfqId(srfqId);
    setSrfqError(null);
    setSrfqMessage(null);
    try {
      const payload: UpdateSupplierRfqRequest = { status };
      await apiFetch(`/api/v1/cases/${caseData.id}/supplier-rfqs/${srfqId}`, {
        method: "PATCH",
        body: payload,
      });
      setSrfqMessage(
        status === "SENT_CONFIRMED"
          ? "SRFQ 발송 완료(SENT_CONFIRMED)로 확인되었습니다."
          : status === "OVERDUE"
            ? "기한 경과(OVERDUE)로 표시되고 독촉 이메일 초안이 생성되었습니다. (Overview 탭 이메일 초안에서 확인)"
            : "SRFQ가 취소되었습니다.",
      );
      await onRefresh();
    } catch (err) {
      setSrfqError(formatApiError(err, "SRFQ 상태 변경에 실패했습니다."));
    } finally {
      setUpdatingSrfqId(null);
    }
  }

  async function handleDownloadSrfqPdf(srfqId: number, srfqNo: string) {
    setDownloadingSrfqId(srfqId);
    setSrfqError(null);
    try {
      await apiDownloadBlob(
        `/api/v1/cases/${caseData.id}/supplier-rfqs/${srfqId}/pdf`,
        `${srfqNo}.pdf`,
      );
    } catch (err) {
      setSrfqError(formatApiError(err, "SRFQ PDF 다운로드에 실패했습니다."));
    } finally {
      setDownloadingSrfqId(null);
    }
  }

  async function handleCompareQuotes() {
    setComparing(true);
    setCompareError(null);
    try {
      const res = await apiFetch<SupplierComparisonResponse>(
        `/api/v1/cases/${caseData.id}/supplier-quotes/compare`,
        { method: "POST" },
      );
      setComparison(res);
      await onRefresh();
    } catch (err) {
      setCompareError(
        formatApiError(err, "공급업체 견적 비교에 실패했습니다."),
      );
    } finally {
      setComparing(false);
    }
  }

  async function handleSelectSupplier(e: FormEvent) {
    e.preventDefault();
    setSubmittingSelection(true);
    setSelectionError(null);
    setSelectionMessage(null);

    try {
      let payload: SelectSupplierQuoteRequest;
      if (selectionMode === "SINGLE") {
        if (!selectedQuoteId) {
          setSelectionError("선정할 공급업체 견적을 선택해 주세요.");
          setSubmittingSelection(false);
          return;
        }
        payload = {
          selection_mode: "SINGLE",
          supplier_quote_id: selectedQuoteId,
          selection_reason: selectionReason.trim() || undefined,
        };
      } else {
        const targetItems =
          procurementItems.length > 0 ? procurementItems : caseData.items;
        const selections: SplitItemSelection[] = [];
        for (const item of targetItems) {
          const cid = getCaseItemId(item);
          const quoteItemId = splitSelections[cid];
          if (!quoteItemId) {
            setSelectionError(
              `품목 #${item.line_no} (${getCaseItemPartNumber(item) || "미상"})의 공급업체를 선택해 주세요.`,
            );
            setSubmittingSelection(false);
            return;
          }
          selections.push({
            case_item_id: cid,
            supplier_quote_item_id: quoteItemId,
          });
        }
        payload = {
          selection_mode: "SPLIT",
          item_selections: selections,
          selection_reason: selectionReason.trim() || undefined,
        };
      }

      const res = await apiFetch<SelectSupplierQuoteResponse>(
        `/api/v1/cases/${caseData.id}/supplier-quotes/select`,
        {
          method: "POST",
          body: payload,
        },
      );
      setSelectionMessage(
        `공급업체 선정이 확정되었습니다 (${res.selection_mode} · 확정 총 원가 ${formatUsd(res.selected_total_cost)}). 이제 Quotation & Approval 탭에서 고객 견적서를 생성할 수 있습니다.`,
      );
      await onRefresh();
    } catch (err) {
      setSelectionError(
        formatApiError(err, "공급업체 선정 확정에 실패했습니다."),
      );
    } finally {
      setSubmittingSelection(false);
    }
  }

  const splitTargetItems =
    procurementItems.length > 0 ? procurementItems : caseData.items;

  return (
    <div className="space-y-6">
      {/* 1. SRFQ Section */}
      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
          <div>
            <h3 className="text-sm font-bold text-slate-900">
              1. 공급업체 견적 요청서 (SRFQ) 관리 ({caseData.supplier_rfqs.length}건)
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              재고 부족(`PROCUREMENT`) 품목에 대해 등록 공급업체별 영문 SRFQ
              초안과 PDF를 생성합니다. (현재 PROCUREMENT 품목:{" "}
              <strong>{procurementItems.length}건</strong>)
            </p>
          </div>
          <Link
            href="/documents"
            className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-700 transition hover:bg-indigo-100"
          >
            <Upload className="h-3.5 w-3.5" />
            공급업체 회신 PDF 업로드 (/documents)
            <ExternalLink className="h-3 w-3" />
          </Link>
        </div>

        {/* Create SRFQ Form */}
        <form
          onSubmit={handleCreateSrfqs}
          className="mt-4 rounded-lg border border-slate-200 bg-slate-50/70 p-4"
        >
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <div>
              <label className="block text-[11px] font-semibold text-slate-700">
                회신 기한 (Due Date, 선택)
              </label>
              <input
                type="date"
                value={dueDate}
                onChange={(e) => setDueDate(e.target.value)}
                disabled={isTerminal}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none disabled:bg-slate-100"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-700">
                특정 공급업체 코드 (쉼표 구분, 비우면 등록 전체)
              </label>
              <input
                type="text"
                value={supplierCodesText}
                onChange={(e) => setSupplierCodesText(e.target.value)}
                disabled={isTerminal}
                placeholder="예: SUP-001, SUP-002"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none disabled:bg-slate-100"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-700">
                요청 메모 (선택)
              </label>
              <input
                type="text"
                value={srfqNotes}
                onChange={(e) => setSrfqNotes(e.target.value)}
                disabled={isTerminal}
                placeholder="Please include origin & lead time"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none disabled:bg-slate-100"
              />
            </div>
          </div>
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] text-slate-500">
              가용재고 확인 후 PROCUREMENT 품목이 있을 때 SRFQ를 생성할 수
              있습니다.
            </span>
            <button
              type="submit"
              disabled={creatingSrfq || isTerminal}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {creatingSrfq ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FilePlus2 className="h-3.5 w-3.5" />
              )}
              SRFQ 초안 생성
            </button>
          </div>
        </form>

        {srfqMessage && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{srfqMessage}</span>
          </div>
        )}
        {srfqError && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{srfqError}</span>
          </div>
        )}

        {/* SRFQ List Table */}
        <div className="mt-4 overflow-x-auto rounded-lg border border-slate-200">
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead className="bg-slate-50 font-semibold text-slate-600">
              <tr>
                <th className="px-3 py-2.5">SRFQ No</th>
                <th className="px-3 py-2.5">공급업체</th>
                <th className="px-3 py-2.5">상태</th>
                <th className="px-3 py-2.5">회신 기한</th>
                <th className="px-3 py-2.5">발송 확인 시각</th>
                <th className="px-3 py-2.5 text-right">액션</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {caseData.supplier_rfqs.length === 0 ? (
                <tr>
                  <td
                    colSpan={6}
                    className="px-4 py-7 text-center text-xs text-slate-500"
                  >
                    생성된 SRFQ가 없습니다. 상단에서 SRFQ 초안을 생성해 주세요.
                  </td>
                </tr>
              ) : (
                caseData.supplier_rfqs.map((srfq) => {
                  const srfqId = getSrfqId(srfq);
                  const meta =
                    SRFQ_STATUS_META[srfq.status] ?? SRFQ_STATUS_META.DRAFT;
                  const busy = updatingSrfqId === srfqId;
                  return (
                    <tr key={srfqId} className="hover:bg-slate-50/70">
                      <td className="px-3 py-2.5 font-mono font-semibold text-slate-900">
                        {srfq.srfq_no}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="font-medium text-slate-800">
                          {srfq.supplier_name}
                        </div>
                        {srfq.erp_supplier_code && (
                          <div className="font-mono text-[10px] text-slate-400">
                            {srfq.erp_supplier_code}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2.5">
                        <span
                          className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${meta.className}`}
                        >
                          {meta.label}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 font-mono text-slate-700">
                        {formatDateOnly(srfq.due_date)}
                      </td>
                      <td className="px-3 py-2.5 text-slate-500">
                        {formatDateTime(srfq.sent_confirmed_at)}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex flex-wrap items-center justify-end gap-1.5">
                          {srfq.status === "DRAFT" && !isTerminal && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                handleUpdateSrfqStatus(srfqId, "SENT_CONFIRMED")
                              }
                              className="inline-flex items-center gap-1 rounded-md border border-sky-200 bg-sky-50 px-2.5 py-1 text-[11px] font-semibold text-sky-700 transition hover:bg-sky-100 disabled:opacity-50"
                            >
                              {busy ? (
                                <Loader2 className="h-3 w-3 animate-spin" />
                              ) : (
                                <Send className="h-3 w-3" />
                              )}
                              발송 확인
                            </button>
                          )}
                          {(srfq.status === "DRAFT" ||
                            srfq.status === "SENT_CONFIRMED") &&
                            !isTerminal && (
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() =>
                                  handleUpdateSrfqStatus(srfqId, "OVERDUE")
                                }
                                title="기한 경과(OVERDUE)로 마킹하고 영문 독촉 이메일 초안을 생성합니다 (Case 상태는 WAITING_SUPPLIER_QUOTES 유지)"
                                className="inline-flex items-center gap-1 rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1 text-[11px] font-semibold text-amber-800 transition hover:bg-amber-100 disabled:opacity-50"
                              >
                                <Clock className="h-3 w-3" />
                                기한 경과 표시 + 독촉 초안
                              </button>
                            )}
                          <button
                            type="button"
                            disabled={downloadingSrfqId === srfqId}
                            onClick={() =>
                              handleDownloadSrfqPdf(srfqId, srfq.srfq_no)
                            }
                            className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:bg-slate-100 disabled:opacity-50"
                          >
                            {downloadingSrfqId === srfqId ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <Download className="h-3 w-3" />
                            )}
                            SRFQ PDF
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* 2. Supplier Quote Comparison Matrix */}
      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
          <div>
            <h3 className="text-sm font-bold text-slate-900">
              2. 공급업체 회신 단가·납기 비교 매트릭스 ({displayQuotes.length}건)
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              결정론적 Python 비교 엔진: 총액 최저 → 납기 최단 순위 산출 및
              마스터 원산지 불일치(`origin_mismatch_flag`) 자동 검출.
            </p>
          </div>
          <div className="flex items-center gap-2">
            {comparison?.comparison_rule && (
              <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 font-mono text-[10px] font-medium text-slate-600">
                {comparison.comparison_rule}
              </span>
            )}
            <button
              type="button"
              onClick={handleCompareQuotes}
              disabled={comparing || caseData.supplier_quotes.length === 0}
              className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-sky-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {comparing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Scale className="h-3.5 w-3.5" />
              )}
              결정론적 단가·납기 비교
            </button>
          </div>
        </div>

        {compareError && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{compareError}</span>
          </div>
        )}

        {displayQuotes.length === 0 ? (
          <div className="mt-4 rounded-lg border border-dashed border-slate-200 bg-slate-50/70 p-6 text-center text-xs text-slate-500">
            아직 접수된 공급업체 회신 견적이 없습니다.{" "}
            <Link
              href="/documents"
              className="font-semibold text-sky-700 underline"
            >
              문서 관리 (/documents)
            </Link>
            에서 `SUPPLIER_QUOTE` 문서를 업로드하고 OCR 검토를 확정해 주세요.
          </div>
        ) : (
          <div className="mt-4 space-y-4">
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              {displayQuotes.map((quote) => {
                const rawQuote = caseData.supplier_quotes.find(
                  (q) => getSupplierQuoteId(q) === quote.supplier_quote_id,
                );
                const isAlreadySelected = rawQuote?.is_selected ?? false;
                const hasOriginMismatch =
                  quote.origin_mismatches.length > 0 ||
                  quote.items.some((i) => i.origin_mismatch_flag);

                return (
                  <div
                    key={quote.supplier_quote_id}
                    className={`rounded-xl border p-4 transition ${
                      quote.is_recommended
                        ? "border-emerald-300 bg-emerald-50/30 ring-1 ring-emerald-200"
                        : isAlreadySelected
                          ? "border-sky-300 bg-sky-50/30"
                          : "border-slate-200 bg-white"
                    }`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          {quote.rank !== null && quote.rank !== undefined ? (
                            <span
                              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold ${
                                quote.rank === 1
                                  ? "bg-emerald-600 text-white"
                                  : "bg-slate-200 text-slate-700"
                              }`}
                            >
                              {quote.rank === 1 && (
                                <Award className="h-3 w-3" />
                              )}
                              Rank {quote.rank}
                            </span>
                          ) : (
                            <span className="inline-flex items-center rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600">
                              비교 전
                            </span>
                          )}
                          {quote.is_recommended && (
                            <span className="rounded-full border border-emerald-300 bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
                              1순위 추천
                            </span>
                          )}
                          {isAlreadySelected && (
                            <span className="rounded-full border border-sky-300 bg-sky-100 px-2 py-0.5 text-[11px] font-semibold text-sky-800">
                              선정됨
                            </span>
                          )}
                        </div>
                        <h4 className="mt-2 text-sm font-bold text-slate-900">
                          {quote.supplier_name}
                        </h4>
                        {quote.erp_supplier_code && (
                          <div className="font-mono text-[11px] text-slate-500">
                            {quote.erp_supplier_code} · Quote #
                            {quote.supplier_quote_id}
                          </div>
                        )}
                      </div>

                      <div className="text-right">
                        <div className="text-[11px] text-slate-500">
                          총 매입 원가 (USD)
                        </div>
                        <div className="font-mono text-lg font-bold text-slate-900">
                          {formatUsd(quote.total_cost)}
                        </div>
                        <div className="mt-0.5 text-xs font-medium text-slate-600">
                          납기:{" "}
                          <strong>
                            {quote.lead_time_days !== null &&
                            quote.lead_time_days !== undefined
                              ? `${quote.lead_time_days}일`
                              : "-"}
                          </strong>
                        </div>
                      </div>
                    </div>

                    {hasOriginMismatch && (
                      <div className="mt-3 flex flex-wrap items-center gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-[11px] text-amber-900">
                        <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600" />
                        <span className="font-semibold">원산지 불일치 경고:</span>
                        {quote.origin_mismatches.length > 0 ? (
                          quote.origin_mismatches.map((m, idx) => (
                            <span
                              key={`${m.part_number}-${idx}`}
                              className="rounded-full border border-amber-300 bg-white px-2 py-0.5 font-mono text-[10px] font-semibold text-amber-900"
                            >
                              {m.part_number}: 마스터 {m.master_origin || "-"} ≠
                              회신 {m.quoted_origin || "-"}
                            </span>
                          ))
                        ) : (
                          <span>일부 품목의 회신 원산지가 마스터와 다릅니다.</span>
                        )}
                      </div>
                    )}

                    {/* Itemized quote breakdown */}
                    <div className="mt-3 overflow-x-auto rounded-lg border border-slate-200 bg-white">
                      <table className="min-w-full divide-y divide-slate-100 text-left text-[11px]">
                        <thead className="bg-slate-50 font-semibold text-slate-600">
                          <tr>
                            <th className="px-2.5 py-1.5">Part No</th>
                            <th className="px-2.5 py-1.5 text-right">수량</th>
                            <th className="px-2.5 py-1.5 text-right">단가</th>
                            <th className="px-2.5 py-1.5 text-right">소계</th>
                            <th className="px-2.5 py-1.5">회신 원산지</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                          {quote.items.map((qi, i) => (
                            <tr key={`${quote.supplier_quote_id}-${qi.part_number}-${i}`}>
                              <td className="px-2.5 py-1.5 font-mono font-semibold text-slate-800">
                                {qi.part_number}
                              </td>
                              <td className="px-2.5 py-1.5 text-right font-mono">
                                {qi.quantity}
                              </td>
                              <td className="px-2.5 py-1.5 text-right font-mono">
                                {formatUsd(qi.unit_price)}
                              </td>
                              <td className="px-2.5 py-1.5 text-right font-mono font-semibold">
                                {formatUsd(qi.line_total)}
                              </td>
                              <td className="px-2.5 py-1.5">
                                <span
                                  className={
                                    qi.origin_mismatch_flag
                                      ? "inline-flex items-center gap-1 rounded-full border border-amber-300 bg-amber-100 px-2 py-0.5 font-semibold text-amber-900"
                                      : "text-slate-700"
                                  }
                                >
                                  {qi.origin_mismatch_flag && (
                                    <AlertTriangle className="h-3 w-3 text-amber-700" />
                                  )}
                                  {qi.quoted_origin || "-"}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* 3. Human-Only Supplier Selection Confirmation Panel */}
            <form
              onSubmit={handleSelectSupplier}
              className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h4 className="text-xs font-bold text-slate-900">
                    3. 담당자 공급업체 선정 확정 (Human Only)
                  </h4>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    기본은 단일 공급업체(SINGLE) 선정이며, 필요 시 품목별 분할
                    선정(SPLIT)으로 전환할 수 있습니다.
                  </p>
                </div>

                <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5 text-xs">
                  <button
                    type="button"
                    onClick={() => setSelectionMode("SINGLE")}
                    disabled={isTerminal}
                    className={`rounded-md px-3 py-1.5 font-semibold transition ${
                      selectionMode === "SINGLE"
                        ? "bg-[#0f172a] text-white"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    단일 공급업체 (SINGLE)
                  </button>
                  <button
                    type="button"
                    onClick={() => setSelectionMode("SPLIT")}
                    disabled={isTerminal}
                    className={`inline-flex items-center gap-1 rounded-md px-3 py-1.5 font-semibold transition ${
                      selectionMode === "SPLIT"
                        ? "bg-[#0f172a] text-white"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    <Split className="h-3 w-3" />
                    품목별 분할 (SPLIT)
                  </button>
                </div>
              </div>

              {selectionMode === "SINGLE" ? (
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {displayQuotes.map((q) => {
                    const checked = selectedQuoteId === q.supplier_quote_id;
                    return (
                      <label
                        key={q.supplier_quote_id}
                        className={`flex cursor-pointer items-center justify-between gap-3 rounded-lg border p-3 text-xs transition ${
                          checked
                            ? "border-sky-500 bg-sky-50/70 ring-1 ring-sky-200"
                            : "border-slate-200 bg-white hover:bg-slate-50"
                        }`}
                      >
                        <div className="flex items-center gap-2.5">
                          <input
                            type="radio"
                            name="single_supplier_quote"
                            checked={checked}
                            onChange={() =>
                              setSelectedQuoteId(q.supplier_quote_id)
                            }
                            disabled={isTerminal}
                            className="h-4 w-4 text-sky-600 focus:ring-sky-500"
                          />
                          <div>
                            <div className="font-semibold text-slate-900">
                              {q.supplier_name}{" "}
                              {q.is_recommended && (
                                <span className="ml-1 rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] text-emerald-800">
                                  추천
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] text-slate-500">
                              {q.erp_supplier_code || `Quote #${q.supplier_quote_id}`}{" "}
                              · 납기{" "}
                              {q.lead_time_days !== null
                                ? `${q.lead_time_days}일`
                                : "-"}
                            </div>
                          </div>
                        </div>
                        <div className="font-mono font-bold text-slate-900">
                          {formatUsd(q.total_cost)}
                        </div>
                      </label>
                    );
                  })}
                </div>
              ) : (
                <div className="space-y-2">
                  {splitTargetItems.map((item) => {
                    const cid = getCaseItemId(item);
                    const candidateOptions = caseData.supplier_quotes
                      .map((sq) => {
                        const match = sq.items.find(
                          (qi) => qi.case_item_id === cid,
                        );
                        const quoteItemId =
                          match?.supplier_quote_item_id ??
                          match?.id ??
                          match?.quote_item_id;
                        if (!match || !quoteItemId) return null;
                        return {
                          supplier_quote_item_id: quoteItemId,
                          label: `${sq.supplier_name} (${sq.erp_supplier_code || `#${getSupplierQuoteId(sq)}`}) — 단가 ${formatUsd(match.unit_price)} / 소계 ${formatUsd(match.line_total)}`,
                        };
                      })
                      .filter(
                        (opt): opt is NonNullable<typeof opt> => opt !== null,
                      );

                    const currentVal = splitSelections[cid]
                      ? String(splitSelections[cid])
                      : "";

                    return (
                      <div
                        key={cid}
                        className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-3.5 py-2.5 text-xs"
                      >
                        <div>
                          <span className="font-mono font-semibold text-slate-900">
                            #{item.line_no} {getCaseItemPartNumber(item) || "-"}
                          </span>
                          <span className="ml-2 text-slate-600">
                            {getCaseItemDescription(item)} ({item.quantity}{" "}
                            {item.unit})
                          </span>
                        </div>
                        <select
                          value={currentVal}
                          disabled={isTerminal || candidateOptions.length === 0}
                          onChange={(e) => {
                            const val = e.target.value;
                            if (!val) return;
                            setSplitSelections((prev) => ({
                              ...prev,
                              [cid]: Number(val),
                            }));
                          }}
                          className="min-w-[280px] rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                        >
                          <option value="">공급업체 선택...</option>
                          {candidateOptions.map((opt) => (
                            <option
                              key={opt.supplier_quote_item_id}
                              value={String(opt.supplier_quote_item_id)}
                            >
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </div>
                    );
                  })}
                </div>
              )}

              <div className="flex flex-wrap items-end justify-between gap-3">
                <div className="min-w-[260px] flex-1">
                  <label className="block text-[11px] font-semibold text-slate-700">
                    선정 사유 (선택)
                  </label>
                  <input
                    type="text"
                    value={selectionReason}
                    onChange={(e) => setSelectionReason(e.target.value)}
                    disabled={isTerminal}
                    placeholder="예: 총액 최저 및 납기 최단, 원산지 일치 확인"
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none disabled:bg-slate-100"
                  />
                </div>
                <button
                  type="submit"
                  disabled={submittingSelection || isTerminal}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {submittingSelection ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  )}
                  공급업체 선정 확정
                </button>
              </div>

              {selectionMessage && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-900">
                  <div className="flex items-center gap-2">
                    <CheckCircle2 className="h-4 w-4 shrink-0" />
                    <span>{selectionMessage}</span>
                  </div>
                  {onSwitchTab && (
                    <button
                      type="button"
                      onClick={() => onSwitchTab("quotation")}
                      className="rounded-md border border-emerald-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-100"
                    >
                      견적서 탭으로 이동 →
                    </button>
                  )}
                </div>
              )}
              {selectionError && (
                <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{selectionError}</span>
                </div>
              )}
            </form>
          </div>
        )}
      </section>
    </div>
  );
}
