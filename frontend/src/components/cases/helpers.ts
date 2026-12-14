import { ApiError } from "@/lib/api";
import {
  CASE_STATUS_META,
  type AgentRunStatus,
  type AgentRunSummary,
  type AgentStopReason,
  type AgentToolCallSummary,
  type CaseDocumentSummary,
  type CaseItemDetail,
  type CaseStatus,
  type CommercialInvoiceItem,
  type CommercialInvoiceResponse,
  type EmailDraftType,
  type FulfillmentSource,
  type PoStatus,
  type PurchaseOrderResponse,
  type QuotationItemResponse,
  type QuotationResponse,
  type QuotationStatus,
  type SrfqItem,
  type SupplierQuoteDetail,
  type SupplierRfqStatus,
} from "@/lib/types";

/**
 * Formats a backend Decimal string as USD without using floating-point arithmetic.
 */
export function formatUsd(
  value: string | number | null | undefined,
  fallback = "-",
): string {
  if (value === null || value === undefined || value === "") {
    return fallback;
  }
  const raw = String(value).trim();
  const match = raw.match(/^(-?)(\d+)(?:\.(\d+))?$/);
  if (!match) {
    return `$${raw}`;
  }
  const [, sign, intPart, fracPart = ""] = match;
  const formattedInt = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const paddedFrac = (fracPart + "00").slice(0, 2);
  return `${sign}$${formattedInt}.${paddedFrac}`;
}

export function formatPercent(
  value: string | number | null | undefined,
  fallback = "-",
): string {
  if (value === null || value === undefined || value === "") {
    return fallback;
  }
  const raw = String(value).trim();
  const match = raw.match(/^(-?)(\d+)(?:\.(\d+))?$/);
  if (!match) {
    return `${raw}%`;
  }
  const [, sign, intPart, fracPart = ""] = match;
  const paddedFrac = (fracPart + "00").slice(0, 2);
  return `${sign}${intPart}.${paddedFrac}%`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "-";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("ko-KR", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatDateOnly(iso: string | null | undefined): string {
  if (!iso) return "-";
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return iso;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toISOString().slice(0, 10);
}

export function formatApiError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    return `${err.code}: ${err.message}`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

export function isNonFobIncoterms(incoterms: string | null | undefined): boolean {
  if (!incoterms) return false;
  const upper = incoterms.trim().toUpperCase();
  return !upper.startsWith("FOB");
}

export function getCaseItemId(item: CaseItemDetail): number {
  return item.id ?? item.case_item_id ?? 0;
}

export function getCaseItemPartNumber(item: CaseItemDetail): string | null {
  return item.matched_part_number || item.part_number || item.raw_part_number || null;
}

export function getCaseItemDescription(item: CaseItemDetail): string {
  return (
    item.matched_product_name ||
    item.product_name ||
    item.raw_description ||
    item.raw_product_name ||
    item.matched_part_number ||
    item.part_number ||
    item.raw_part_number ||
    "-"
  );
}

export function getDocumentId(doc: CaseDocumentSummary): number {
  return doc.document_id ?? doc.id ?? 0;
}

export function getDocumentName(doc: CaseDocumentSummary): string {
  return doc.file_name || doc.original_filename || `document-${getDocumentId(doc)}`;
}

export function getSrfqId(srfq: SrfqItem): number {
  return srfq.id ?? srfq.srfq_id ?? 0;
}

export function getSupplierQuoteId(quote: SupplierQuoteDetail): number {
  return quote.supplier_quote_id ?? quote.id ?? 0;
}

export function getQuotationId(q: QuotationResponse): number {
  return q.quotation_id ?? q.id ?? 0;
}

export function getQuotationMarkup(q: QuotationResponse): string {
  return q.applied_markup_rate ?? q.markup_rate ?? "25.00";
}

export function getQuotationMinMargin(q: QuotationResponse): string {
  return q.min_gross_margin_rate ?? q.min_gross_margin_threshold ?? "15.00";
}

export function getQuotationItemLineTotal(item: QuotationItemResponse): string {
  return item.line_total ?? item.line_sell ?? "0.00";
}

export function getPoId(po: PurchaseOrderResponse): number {
  return po.po_id ?? po.id ?? 0;
}

export function getInvoiceId(inv: CommercialInvoiceResponse): number {
  return inv.invoice_id ?? inv.id ?? 0;
}

export function getInvoiceSubtotal(inv: CommercialInvoiceResponse): string {
  return inv.total_sell ?? inv.subtotal_amount ?? "0.00";
}

export function getInvoiceGrandTotal(inv: CommercialInvoiceResponse): string {
  return inv.grand_total ?? inv.total_amount ?? "0.00";
}

export function getInvoiceItems(inv: CommercialInvoiceResponse): CommercialInvoiceItem[] {
  return inv.items ?? inv.items_snapshot_json ?? [];
}

export const FULFILLMENT_BADGE_META: Record<
  FulfillmentSource,
  { label: string; className: string }
> = {
  INVENTORY: {
    label: "INVENTORY (재고 출고)",
    className: "border-emerald-200 bg-emerald-50 text-emerald-800",
  },
  PROCUREMENT: {
    label: "PROCUREMENT (조달 필요)",
    className: "border-amber-200 bg-amber-50 text-amber-800",
  },
  PENDING: {
    label: "PENDING (미확인)",
    className: "border-slate-200 bg-slate-100 text-slate-600",
  },
};

export const SRFQ_STATUS_META: Record<
  SupplierRfqStatus,
  { label: string; className: string }
> = {
  DRAFT: {
    label: "초안 (DRAFT)",
    className: "border-slate-200 bg-slate-100 text-slate-700",
  },
  SENT_CONFIRMED: {
    label: "발송 확인",
    className: "border-sky-200 bg-sky-50 text-sky-800",
  },
  QUOTED: {
    label: "회신 접수",
    className: "border-emerald-200 bg-emerald-50 text-emerald-800",
  },
  OVERDUE: {
    label: "기한 경과 (OVERDUE)",
    className: "border-rose-200 bg-rose-50 text-rose-800",
  },
  CANCELLED: {
    label: "취소",
    className: "border-zinc-200 bg-zinc-100 text-zinc-600",
  },
};

export const QUOTATION_STATUS_META: Record<
  QuotationStatus,
  { label: string; className: string }
> = {
  DRAFT: {
    label: "초안",
    className: "border-slate-200 bg-slate-100 text-slate-700",
  },
  PENDING_APPROVAL: {
    label: "승인 대기",
    className: "border-violet-200 bg-violet-50 text-violet-800",
  },
  APPROVED: {
    label: "승인 완료",
    className: "border-emerald-200 bg-emerald-50 text-emerald-800",
  },
  REJECTED: {
    label: "반려",
    className: "border-rose-200 bg-rose-50 text-rose-800",
  },
  SUPERSEDED: {
    label: "이전 버전",
    className: "border-zinc-200 bg-zinc-100 text-zinc-500",
  },
};

export const PO_STATUS_META: Record<
  PoStatus,
  { label: string; className: string }
> = {
  CREATED: {
    label: "생성됨 (CREATED)",
    className: "border-slate-200 bg-slate-100 text-slate-700",
  },
  ERP_SYNC_PENDING: {
    label: "ERP 대기",
    className: "border-amber-200 bg-amber-50 text-amber-800",
  },
  ERP_SYNCED: {
    label: "ERP 동기화 완료",
    className: "border-emerald-200 bg-emerald-50 text-emerald-800",
  },
  ERP_SYNC_FAILED: {
    label: "ERP 동기화 실패",
    className: "border-rose-200 bg-rose-50 text-rose-800",
  },
  CANCELLED: {
    label: "취소",
    className: "border-zinc-200 bg-zinc-100 text-zinc-600",
  },
};

export const EMAIL_DRAFT_TYPE_LABEL: Record<EmailDraftType, string> = {
  SUPPLIER_RFQ: "공급업체 견적 요청 (SRFQ)",
  SUPPLIER_REMINDER: "공급업체 회신 독촉 (Reminder)",
  CUSTOMER_QUOTATION_REPLY: "고객 견적 회신 (Quotation Reply)",
  CLARIFICATION_REQUEST: "고객 확인 요청 (Clarification)",
};

export const AGENT_RUN_STATUS_META: Record<
  AgentRunStatus,
  { label: string; className: string }
> = {
  RUNNING: {
    label: "실행 중",
    className: "border-sky-200 bg-sky-50 text-sky-800",
  },
  PAUSED: {
    label: "일시정지",
    className: "border-amber-200 bg-amber-50 text-amber-800",
  },
  COMPLETED: {
    label: "완료",
    className: "border-emerald-200 bg-emerald-50 text-emerald-800",
  },
  FAILED: {
    label: "실패",
    className: "border-rose-200 bg-rose-50 text-rose-800",
  },
};

export const AGENT_STOP_REASON_LABEL: Record<AgentStopReason, string> = {
  NEEDS_CLARIFICATION: "담당자 확인 대기",
  WAITING_SUPPLIER_QUOTES: "공급업체 회신 대기",
  QUOTATION_CREATED: "견적 초안 생성",
  MAX_STEPS_REACHED: "최대 단계 도달",
  COMPLETED: "완료",
  ERROR: "오류",
};

export function formatAgentStopReason(
  reason: AgentStopReason | string | null | undefined,
): string | null {
  if (!reason) return null;
  return AGENT_STOP_REASON_LABEL[reason as AgentStopReason] ?? "처리 중단";
}

export function formatCaseStatusLabel(
  status: CaseStatus | string | null | undefined,
): string {
  if (!status) return "-";
  const meta = CASE_STATUS_META[status as CaseStatus];
  return meta ? meta.labelKo : status;
}

export interface BlockedToolCallInfo {
  blockedCount: number;
  hasSecurityWarning: boolean;
}

export function getBlockedToolCallInfo(
  run: Pick<
    AgentRunSummary,
    "tool_calls" | "summary_message" | "assistant_summary"
  >,
  overrideToolCalls?: AgentToolCallSummary[],
): BlockedToolCallInfo {
  const calls = overrideToolCalls ?? run.tool_calls ?? [];
  const blockedCount = calls.filter((tc) => tc.status === "BLOCKED").length;
  const combinedSummary = `${run.assistant_summary ?? ""} ${run.summary_message ?? ""}`;
  const hasSecurityWarning =
    blockedCount > 0 || combinedSummary.includes("[보안 경고]");
  return { blockedCount, hasSecurityWarning };
}
