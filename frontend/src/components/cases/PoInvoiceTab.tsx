"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  FileCheck2,
  Info,
  Loader2,
  Package,
  RefreshCw,
  Ship,
  ShoppingCart,
} from "lucide-react";

import { ApiError, apiDownloadBlob, apiFetch } from "@/lib/api";
import type {
  CaseDetailResponse,
  CommercialInvoiceResponse,
  CreateInvoiceRequest,
  CreatePurchaseOrderRequest,
  PurchaseOrderResponse,
  PurchaseOrderSyncErpResponse,
} from "@/lib/types";
import {
  PO_STATUS_META,
  formatApiError,
  formatCaseStatusLabel,
  formatDateOnly,
  formatDateTime,
  formatUsd,
  getInvoiceGrandTotal,
  getInvoiceId,
  getInvoiceItems,
  getInvoiceSubtotal,
  getPoId,
} from "./helpers";

interface PoInvoiceTabProps {
  caseData: CaseDetailResponse;
  onRefresh: () => Promise<void>;
}

export function PoInvoiceTab({ caseData, onRefresh }: PoInvoiceTabProps) {
  const approvedQuotation = useMemo(
    () => caseData.quotations.find((q) => q.status === "APPROVED") ?? null,
    [caseData.quotations],
  );

  const procurementCount = useMemo(
    () =>
      caseData.items.filter((i) => i.fulfillment_source === "PROCUREMENT")
        .length,
    [caseData.items],
  );
  const inventoryCount = useMemo(
    () =>
      caseData.items.filter((i) => i.fulfillment_source === "INVENTORY").length,
    [caseData.items],
  );

  // Step 1: Confirm Order
  const [confirmingOrder, setConfirmingOrder] = useState(false);
  const [orderMessage, setOrderMessage] = useState<string | null>(null);
  const [orderError, setOrderError] = useState<string | null>(null);

  // Step 2: Purchase Orders
  const [expectedDeliveryDate, setExpectedDeliveryDate] = useState("");
  const [poNotes, setPoNotes] = useState("");
  const [creatingPo, setCreatingPo] = useState(false);
  const [poMessage, setPoMessage] = useState<string | null>(null);
  const [poInfoBanner, setPoInfoBanner] = useState<string | null>(null);
  const [poError, setPoError] = useState<string | null>(null);
  const [downloadingPoId, setDownloadingPoId] = useState<number | null>(null);
  const [retryingPoId, setRetryingPoId] = useState<number | null>(null);

  // Step 3: Commercial Invoice
  const [shipmentDate, setShipmentDate] = useState(() =>
    new Date().toISOString().slice(0, 10),
  );
  const [vesselOrFlight, setVesselOrFlight] = useState("");
  const [invoicePaymentTerms, setInvoicePaymentTerms] = useState(
    approvedQuotation?.payment_terms ||
      caseData.customer_payment_terms ||
      "T/T 30 days",
  );
  const [creatingInvoice, setCreatingInvoice] = useState(false);
  const [invoiceMessage, setInvoiceMessage] = useState<string | null>(null);
  const [invoiceError, setInvoiceError] = useState<string | null>(null);
  const [downloadingInvoiceId, setDownloadingInvoiceId] = useState<
    number | null
  >(null);

  useEffect(() => {
    setInvoicePaymentTerms(
      approvedQuotation?.payment_terms ||
        caseData.customer_payment_terms ||
        "T/T 30 days",
    );
  }, [approvedQuotation?.payment_terms, caseData.customer_payment_terms]);

  async function handleConfirmOrder() {
    setConfirmingOrder(true);
    setOrderError(null);
    setOrderMessage(null);
    try {
      await apiFetch(`/api/v1/cases/${caseData.id}/confirm-order`, {
        method: "POST",
      });
      setOrderMessage(
        "수주가 확정되었습니다. 이제 발주서(PO) 또는 상업송장(Invoice)을 생성할 수 있습니다.",
      );
      await onRefresh();
    } catch (err) {
      setOrderError(formatApiError(err, "수주 확정에 실패했습니다."));
    } finally {
      setConfirmingOrder(false);
    }
  }

  async function handleCreatePo(e: FormEvent) {
    e.preventDefault();
    setCreatingPo(true);
    setPoError(null);
    setPoMessage(null);
    setPoInfoBanner(null);

    try {
      const payload: CreatePurchaseOrderRequest = {
        case_id: caseData.id,
        expected_delivery_date: expectedDeliveryDate || null,
        notes: poNotes.trim() || null,
      };
      const res = await apiFetch<
        PurchaseOrderResponse & { purchase_orders?: PurchaseOrderResponse[] }
      >("/api/v1/purchase-orders", {
        method: "POST",
        body: payload,
      });
      setPoNotes("");
      const createdList =
        res.purchase_orders && res.purchase_orders.length > 0
          ? res.purchase_orders
          : [res];
      const poNos = createdList.map((p) => p.po_no).join(", ");
      const excludedCount = res.excluded_inventory_item_count ?? 0;
      const hasFailedSync = createdList.some(
        (p) => p.status === "ERP_SYNC_FAILED",
      );
      if (hasFailedSync) {
        setPoInfoBanner(
          `발주서(${poNos})가 생성되었으나 ERP 연동이 일시 실패했습니다. 아래 'ERP 등록 재시도' 버튼으로 동일 멱등키 기반 복구를 실행해 주세요.`,
        );
      } else {
        setPoMessage(
          `발주서(${poNos})가 생성되었습니다. (외부 조달 품목 전용${
            excludedCount > 0 ? `, 사내 재고 출고 ${excludedCount}건 제외` : ""
          }, 중복 방지 멱등키 발급 완료)`,
        );
      }
      await onRefresh();
    } catch (err) {
      if (err instanceof ApiError && err.code === "NO_PROCUREMENT_ITEMS") {
        setPoInfoBanner(
          "모든 품목이 사내 가용재고로 출고되므로 공급업체 발주서(PO) 생성 대상 품목이 없습니다. 아래 3단계 상업송장(Commercial Invoice) 발행으로 바로 진행해 주세요.",
        );
      } else {
        setPoError(formatApiError(err, "발주서(PO) 생성에 실패했습니다."));
      }
    } finally {
      setCreatingPo(false);
    }
  }

  async function handleRetryPoSync(poId: number) {
    setRetryingPoId(poId);
    setPoError(null);
    setPoMessage(null);
    setPoInfoBanner(null);
    try {
      const res = await apiFetch<PurchaseOrderSyncErpResponse>(
        `/api/v1/purchase-orders/${poId}/sync-erp`,
        {
          method: "POST",
        },
      );
      if (res.status === "ERP_SYNC_FAILED") {
        setPoError(
          res.erp_error_message || "ERP 발주 등록 재시도에 실패했습니다.",
        );
      } else {
        const erpPoLabel = res.erp_po_no
          ? `ERP 발주번호 ${res.erp_po_no}`
          : `발주서 ${res.po_no}`;
        if (res.idempotent_replay) {
          setPoMessage(
            `중복 방지 복구 완료 — 동일 멱등키로 기존 등록 건(${erpPoLabel})을 안전하게 확인했습니다.`,
          );
        } else {
          setPoMessage(
            `ERP 발주 등록이 완료되었습니다 (${erpPoLabel}${
              res.retry_count && res.retry_count > 0
                ? `, 재시도 ${res.retry_count}회`
                : ""
            }).`,
          );
        }
      }
      await onRefresh();
    } catch (err) {
      setPoError(formatApiError(err, "Mock ERP 발주 등록 재시도에 실패했습니다."));
      await onRefresh();
    } finally {
      setRetryingPoId(null);
    }
  }

  async function handleDownloadPoPdf(poId: number, poNo: string) {
    setDownloadingPoId(poId);
    setPoError(null);
    try {
      await apiDownloadBlob(
        `/api/v1/purchase-orders/${poId}/pdf`,
        `${poNo}.pdf`,
      );
    } catch (err) {
      setPoError(formatApiError(err, "발주서 PDF 다운로드에 실패했습니다."));
    } finally {
      setDownloadingPoId(null);
    }
  }

  async function handleCreateInvoice(e: FormEvent) {
    e.preventDefault();
    if (!shipmentDate) {
      setInvoiceError("선적 예정일(Shipment Date)을 입력해 주세요.");
      return;
    }
    setCreatingInvoice(true);
    setInvoiceError(null);
    setInvoiceMessage(null);
    try {
      const payload: CreateInvoiceRequest = {
        case_id: caseData.id,
        shipment_date: shipmentDate,
        vessel_or_flight: vesselOrFlight.trim() || null,
        payment_terms: invoicePaymentTerms.trim() || undefined,
      };
      const inv = await apiFetch<CommercialInvoiceResponse>(
        "/api/v1/invoices",
        {
          method: "POST",
          body: payload,
        },
      );
      setInvoiceMessage(
        `상업송장 ${inv.invoice_no} 발행이 완료되었으며 거래 건이 완료 상태로 전이되었습니다.`,
      );
      await onRefresh();
    } catch (err) {
      setInvoiceError(formatApiError(err, "상업송장 발행에 실패했습니다."));
    } finally {
      setCreatingInvoice(false);
    }
  }

  async function handleDownloadInvoicePdf(invId: number, invNo: string) {
    setDownloadingInvoiceId(invId);
    setInvoiceError(null);
    try {
      await apiDownloadBlob(`/api/v1/invoices/${invId}/pdf`, `${invNo}.pdf`);
    } catch (err) {
      setInvoiceError(
        formatApiError(err, "상업송장 PDF 다운로드에 실패했습니다."),
      );
    } finally {
      setDownloadingInvoiceId(null);
    }
  }

  const isOrdered = caseData.status === "ORDERED";
  const isInvoiced = caseData.status === "INVOICED";
  const isOrderedOrInvoiced = isOrdered || isInvoiced;
  const hasActiveInvoice = caseData.invoices.some((i) => i.status !== "VOID");

  return (
    <div className="space-y-6">
      {/* Step 1: Confirm Order (APPROVED -> ORDERED) */}
      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <div
              className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg font-mono text-xs font-bold ${
                isOrderedOrInvoiced
                  ? "bg-emerald-100 text-emerald-800"
                  : caseData.status === "APPROVED"
                    ? "bg-indigo-600 text-white"
                    : "bg-slate-100 text-slate-500"
              }`}
            >
              01
            </div>
            <div>
              <h3 className="text-sm font-bold text-slate-900">
                1단계: 고객 수주 확정 (견적 승인 → 수주 확정)
              </h3>
              <p className="mt-0.5 text-xs text-slate-500">
                승인된 견적에 대해 고객 발주 의사를 확인한 후 담당자가 직접
                수주를 확정합니다.
              </p>
            </div>
          </div>

          {isOrderedOrInvoiced ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800">
              <CheckCircle2 className="h-4 w-4 text-emerald-600" />
              수주 확정 완료 ({formatCaseStatusLabel(caseData.status)})
            </span>
          ) : (
            <button
              type="button"
              onClick={handleConfirmOrder}
              disabled={confirmingOrder || caseData.status !== "APPROVED"}
              title={
                caseData.status !== "APPROVED"
                  ? "견적 승인 상태에서만 수주 확정이 가능합니다."
                  : "수주 확정 실행"
              }
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-500"
            >
              {confirmingOrder ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <CheckCircle2 className="h-3.5 w-3.5" />
              )}
              수주 확정
            </button>
          )}
        </div>

        {orderMessage && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-900">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{orderMessage}</span>
          </div>
        )}
        {orderError && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{orderError}</span>
          </div>
        )}
      </section>

      {/* Step 2: Purchase Order (PO) — PROCUREMENT items only */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
          <div className="flex items-start gap-3">
            <div
              className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg font-mono text-xs font-bold ${
                caseData.purchase_orders.length > 0
                  ? "bg-emerald-100 text-emerald-800"
                  : isOrdered
                    ? "bg-[#0f172a] text-white"
                    : "bg-slate-100 text-slate-500"
              }`}
            >
              02
            </div>
            <div>
              <h3 className="text-sm font-bold text-slate-900">
                2단계: 발주서 (Purchase Order) 생성 &amp; PDF (
                {caseData.purchase_orders.length}건)
              </h3>
              <p className="mt-0.5 text-xs text-slate-500">
                고유 UUID 멱등키로 중복 발주를 차단하며, 영문 발주서 PDF를
                생성하고 ERP에 등록합니다.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 font-semibold text-amber-800">
              <ShoppingCart className="h-3 w-3" />
              외부 조달 품목: {procurementCount}건
            </span>
            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 font-semibold text-emerald-800">
              <Package className="h-3 w-3" />
              사내 재고 (발주 제외): {inventoryCount}건
            </span>
          </div>
        </div>

        <div className="flex items-start gap-2 rounded-lg border border-sky-200 bg-sky-50/80 px-3.5 py-2.5 text-xs text-sky-900">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-600" />
          <span>
            발주서에는 <strong>외부 조달 품목</strong>만 포함됩니다. 사내 재고
            출고 품목은 발주서에서 자동 제외되며, 전 품목 재고 출고 건은 발주서
            없이 3단계 상업송장을 바로 발행할 수 있습니다.
          </span>
        </div>

        {isOrdered && (
          <form
            onSubmit={handleCreatePo}
            className="rounded-lg border border-slate-200 bg-slate-50/70 p-4"
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              <div>
                <label className="block text-[11px] font-semibold text-slate-700">
                  납품 희망일 (Expected Delivery Date)
                </label>
                <input
                  type="date"
                  value={expectedDeliveryDate}
                  onChange={(e) => setExpectedDeliveryDate(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div className="md:col-span-2">
                <label className="block text-[11px] font-semibold text-slate-700">
                  발주 요청 메모 (Notes, 선택)
                </label>
                <input
                  type="text"
                  value={poNotes}
                  onChange={(e) => setPoNotes(e.target.value)}
                  placeholder="예: 검수용 성적서(Mill Test Certificate) 동봉 요청"
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>
            <div className="mt-3 flex justify-end">
              <button
                type="submit"
                disabled={creatingPo}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50"
              >
                {creatingPo ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <ShoppingCart className="h-3.5 w-3.5" />
                )}
                발주서(PO) 생성
              </button>
            </div>
          </form>
        )}

        {poMessage && (
          <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-900">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{poMessage}</span>
          </div>
        )}
        {poInfoBanner && (
          <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
            <span>{poInfoBanner}</span>
          </div>
        )}
        {poError && (
          <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{poError}</span>
          </div>
        )}

        {caseData.purchase_orders.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 p-5 text-center text-xs text-slate-500">
            생성된 발주서(PO)가 없습니다.
            {!isOrderedOrInvoiced &&
              " 먼저 1단계에서 수주를 확정해 주세요."}
          </div>
        ) : (
          <div className="space-y-4">
            {caseData.purchase_orders.map((po) => {
              const poId = getPoId(po);
              const meta = PO_STATUS_META[po.status] ?? PO_STATUS_META.CREATED;
              const statusLabel =
                po.status === "CREATED" ? "발주서 생성됨" : meta.label;
              const canRetryErpSync =
                po.status === "ERP_SYNC_FAILED" ||
                po.status === "CREATED" ||
                po.status === "ERP_SYNC_PENDING";
              return (
                <div
                  key={poId}
                  className="rounded-xl border border-slate-200 bg-slate-50/40 p-4 space-y-3"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-sm font-bold text-slate-900">
                          {po.po_no}
                        </span>
                        <span
                          className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-semibold ${meta.className}`}
                        >
                          {statusLabel}
                        </span>
                        {po.erp_po_no && (
                          <span className="rounded border border-emerald-200 bg-white px-2 py-0.5 font-mono text-[10px] font-semibold text-emerald-700">
                            ERP 발주번호: {po.erp_po_no}
                          </span>
                        )}
                      </div>
                      <div className="text-xs text-slate-700">
                        공급업체: <strong>{po.supplier_name}</strong>
                        {po.erp_supplier_code && (
                          <span className="ml-1.5 font-mono text-[11px] text-slate-500">
                            ({po.erp_supplier_code})
                          </span>
                        )}
                        {po.expected_delivery_date && (
                          <span className="ml-2 text-slate-500">
                            · 납품 예정일:{" "}
                            {formatDateOnly(po.expected_delivery_date)}
                          </span>
                        )}
                      </div>
                      <div className="font-mono text-[11px] text-slate-500">
                        중복 방지 멱등키: {po.idempotency_key}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <div className="mr-2 text-right">
                        <div className="text-[10px] text-slate-500">
                          발주 금액 (USD)
                        </div>
                        <div className="font-mono text-base font-bold text-slate-900">
                          {formatUsd(po.total_amount)}
                        </div>
                      </div>
                      {canRetryErpSync && (
                        <button
                          type="button"
                          disabled={retryingPoId === poId}
                          onClick={() => handleRetryPoSync(poId)}
                          className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                        >
                          {retryingPoId === poId ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <RefreshCw className="h-3.5 w-3.5" />
                          )}
                          ERP 등록 재시도
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={downloadingPoId === poId}
                        onClick={() => handleDownloadPoPdf(poId, po.po_no)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                      >
                        {downloadingPoId === poId ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Download className="h-3.5 w-3.5" />
                        )}
                        발주서 PDF 다운로드
                      </button>
                    </div>
                  </div>

                  {po.status === "ERP_SYNC_FAILED" && po.erp_error_message && (
                    <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                      <span>ERP 연동 오류: {po.erp_error_message}</span>
                    </div>
                  )}

                  {po.notes && (
                    <div className="text-xs text-slate-600">
                      메모: {po.notes}
                    </div>
                  )}

                  <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
                    <table className="min-w-full divide-y divide-slate-100 text-left text-xs">
                      <thead className="bg-slate-50 font-semibold text-slate-600">
                        <tr>
                          <th className="px-3 py-2">Part Number</th>
                          <th className="px-3 py-2">Product Name</th>
                          <th className="px-3 py-2 text-right">Qty</th>
                          <th className="px-3 py-2 text-right">Unit Cost</th>
                          <th className="px-3 py-2 text-right">Line Total</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {po.items.map((item, idx) => (
                          <tr key={item.id ?? `${poId}-${item.part_number}-${idx}`}>
                            <td className="px-3 py-2 font-mono font-semibold text-slate-900">
                              {item.part_number}
                            </td>
                            <td className="px-3 py-2 text-slate-700">
                              {item.product_name}
                            </td>
                            <td className="px-3 py-2 text-right font-mono">
                              {item.quantity} {item.unit || "EA"}
                            </td>
                            <td className="px-3 py-2 text-right font-mono">
                              {formatUsd(item.unit_cost)}
                            </td>
                            <td className="px-3 py-2 text-right font-mono font-semibold text-slate-900">
                              {formatUsd(item.line_total)}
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
        )}
      </section>

      {/* Step 3: Commercial Invoice (ORDERED -> INVOICED) */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
          <div className="flex items-start gap-3">
            <div
              className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg font-mono text-xs font-bold ${
                isInvoiced
                  ? "bg-emerald-600 text-white"
                  : isOrdered
                    ? "bg-[#0f172a] text-white"
                    : "bg-slate-100 text-slate-500"
              }`}
            >
              03
            </div>
            <div>
              <h3 className="text-sm font-bold text-slate-900">
                3단계: 상업송장 (Commercial Invoice) 발행 및 거래 완료
              </h3>
              <p className="mt-0.5 text-xs text-slate-500">
                선적일, 선박/항공편명, 결제 조건 및 품목별 HS 코드·원산지를
                검증하여 상업송장을 발행하고 거래 건을 완료 처리합니다.
              </p>
            </div>
          </div>
          {isInvoiced && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-800">
              <FileCheck2 className="h-3.5 w-3.5 text-emerald-600" />
              거래 완료
            </span>
          )}
        </div>

        {isOrdered && !hasActiveInvoice && (
          <form
            onSubmit={handleCreateInvoice}
            className="rounded-lg border border-slate-200 bg-slate-50/70 p-4"
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              <div>
                <label className="block text-[11px] font-semibold text-slate-700">
                  선적 예정일 (Shipment Date){" "}
                  <span className="text-rose-600">*</span>
                </label>
                <input
                  type="date"
                  required
                  value={shipmentDate}
                  onChange={(e) => setShipmentDate(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700">
                  선박명 / 항공편 (Vessel or Flight)
                </label>
                <input
                  type="text"
                  value={vesselOrFlight}
                  onChange={(e) => setVesselOrFlight(e.target.value)}
                  placeholder="MV BUSAN EXPRESS"
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700">
                  결제 조건 (Payment Terms)
                </label>
                <input
                  type="text"
                  value={invoicePaymentTerms}
                  onChange={(e) => setInvoicePaymentTerms(e.target.value)}
                  placeholder="T/T 30 days"
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>
            <div className="mt-3 flex justify-end">
              <button
                type="submit"
                disabled={creatingInvoice}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-emerald-700 disabled:opacity-50"
              >
                {creatingInvoice ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Ship className="h-3.5 w-3.5" />
                )}
                상업송장(Commercial Invoice) 발행
              </button>
            </div>
          </form>
        )}

        {invoiceMessage && (
          <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-900">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{invoiceMessage}</span>
          </div>
        )}
        {invoiceError && (
          <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{invoiceError}</span>
          </div>
        )}

        {caseData.invoices.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 p-5 text-center text-xs text-slate-500">
            아직 발행된 상업송장이 없습니다.
            {!isOrderedOrInvoiced &&
              " 수주 확정 후 상업송장을 발행할 수 있습니다."}
          </div>
        ) : (
          <div className="space-y-4">
            {caseData.invoices.map((inv) => {
              const invId = getInvoiceId(inv);
              const invItems = getInvoiceItems(inv);
              return (
                <div
                  key={invId}
                  className="rounded-xl border border-emerald-200 bg-emerald-50/20 p-4 space-y-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-sm font-bold text-slate-900">
                          {inv.invoice_no}
                        </span>
                        <span className="rounded-full border border-emerald-200 bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                          {inv.status === "VOID" ? "취소됨" : "발행 완료"}
                        </span>
                        {inv.quotation_no && (
                          <span className="font-mono text-[11px] text-slate-500">
                            Ref: {inv.quotation_no}
                          </span>
                        )}
                      </div>
                      <div className="text-xs text-slate-600">
                        선적일: <strong>{formatDateOnly(inv.shipment_date)}</strong>
                        {inv.vessel_or_flight && (
                          <span> · 선박/항공편: {inv.vessel_or_flight}</span>
                        )}
                        {inv.issued_at && (
                          <span> · 발행: {formatDateTime(inv.issued_at)}</span>
                        )}
                      </div>
                    </div>

                    <button
                      type="button"
                      disabled={downloadingInvoiceId === invId}
                      onClick={() =>
                        handleDownloadInvoicePdf(invId, inv.invoice_no)
                      }
                      className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                    >
                      {downloadingInvoiceId === invId ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Download className="h-3.5 w-3.5" />
                      )}
                      상업송장 PDF 다운로드
                    </button>
                  </div>

                  {/* Invoice Trade & Total Summary */}
                  <div className="grid grid-cols-2 gap-3 rounded-lg border border-slate-200 bg-white p-3.5 text-xs md:grid-cols-5">
                    <div>
                      <span className="text-[11px] text-slate-500">
                        Incoterms
                      </span>
                      <div className="font-semibold text-slate-900">
                        {inv.incoterms}
                      </div>
                    </div>
                    <div>
                      <span className="text-[11px] text-slate-500">
                        POL → POD
                      </span>
                      <div className="font-medium text-slate-800">
                        {inv.port_of_loading} → {inv.port_of_discharge}
                      </div>
                    </div>
                    <div>
                      <span className="text-[11px] text-slate-500">
                        Payment Terms
                      </span>
                      <div className="font-medium text-slate-800">
                        {inv.payment_terms}
                      </div>
                    </div>
                    <div>
                      <span className="text-[11px] text-slate-500">
                        Subtotal / Surcharge
                      </span>
                      <div className="font-mono font-medium text-slate-800">
                        {formatUsd(getInvoiceSubtotal(inv))} +{" "}
                        {formatUsd(inv.surcharge_amount)}
                      </div>
                    </div>
                    <div>
                      <span className="text-[11px] font-semibold text-emerald-700">
                        Grand Total (USD)
                      </span>
                      <div className="font-mono text-base font-bold text-emerald-900">
                        {formatUsd(getInvoiceGrandTotal(inv))}
                      </div>
                    </div>
                  </div>

                  {/* Invoice Items Table */}
                  <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
                    <table className="min-w-full divide-y divide-slate-100 text-left text-xs">
                      <thead className="bg-slate-50 font-semibold text-slate-600">
                        <tr>
                          <th className="px-3 py-2">Part Number</th>
                          <th className="px-3 py-2">HS Code</th>
                          <th className="px-3 py-2">Origin Country</th>
                          <th className="px-3 py-2 text-right">Qty</th>
                          <th className="px-3 py-2 text-right">Unit Price</th>
                          <th className="px-3 py-2 text-right">
                            Line Total (USD)
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {invItems.map((item, idx) => (
                          <tr key={`${invId}-${item.part_number}-${idx}`}>
                            <td className="px-3 py-2 font-mono font-semibold text-slate-900">
                              {item.part_number}
                            </td>
                            <td className="px-3 py-2 font-mono text-slate-700">
                              {item.hs_code}
                            </td>
                            <td className="px-3 py-2 text-slate-700">
                              {item.origin_country}
                            </td>
                            <td className="px-3 py-2 text-right font-mono">
                              {item.quantity} {item.unit || "EA"}
                            </td>
                            <td className="px-3 py-2 text-right font-mono">
                              {formatUsd(item.unit_sell_price)}
                            </td>
                            <td className="px-3 py-2 text-right font-mono font-bold text-slate-900">
                              {formatUsd(item.line_total)}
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
        )}
      </section>
    </div>
  );
}
