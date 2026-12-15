"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Download,
  FileText,
  Loader2,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";

import { ApiError, apiDownloadBlob, apiFetch } from "@/lib/api";
import type {
  DocumentDetailResponse,
  DocumentReviewRequest,
  DocumentReviewResponse,
  DocumentType,
  ExtractionMethod,
  ReviewStatus,
  UncertainField,
} from "@/lib/types";

interface OcrReviewModalProps {
  documentId: number;
  onClose: () => void;
  onReviewed?: (result: DocumentReviewResponse) => void;
  onUpdated?: (detail: DocumentDetailResponse) => void;
}

interface RfqItemFormRow {
  line_no: number;
  extracted_part_number: string;
  raw_description: string;
  quantity: string;
  unit: string;
}

interface RfqFormState {
  customer_name: string;
  contact_email: string;
  incoterms: string;
  port_of_discharge: string;
  requested_delivery_text: string;
  requested_delivery_days: string;
  items: RfqItemFormRow[];
}

interface QuoteItemFormRow {
  line_no: number;
  extracted_part_number: string;
  raw_description: string;
  quantity: string;
  unit_price: string;
  quoted_origin: string;
  lead_time_days: string;
}

interface QuoteFormState {
  supplier_name: string;
  erp_supplier_code: string;
  currency: string;
  lead_time_days: string;
  valid_until: string;
  items: QuoteItemFormRow[];
}

function asString(value: unknown): string {
  if (value === null || value === undefined) return "";
  return String(value);
}

function asRecord(value: unknown): Record<string, unknown> {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
  return {};
}

function normalizeUncertainFields(raw: unknown): UncertainField[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((entry): UncertainField | null => {
      if (typeof entry === "string" && entry.trim()) {
        return { field: entry.trim(), reason: "신뢰도 기준 미만 또는 확인 필요" };
      }
      if (entry && typeof entry === "object") {
        const rec = entry as Record<string, unknown>;
        const field = asString(rec.field || rec.name || rec.path).trim();
        if (!field) return null;
        const reason =
          asString(rec.reason || rec.message || rec.note).trim() ||
          "추출 신뢰도 확인 필요";
        return { field, reason };
      }
      return null;
    })
    .filter((item): item is UncertainField => item !== null);
}

function formatFileSize(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return "-";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function parseConfidence(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const num = Number(value);
  if (Number.isNaN(num)) return null;
  return Math.max(0, Math.min(100, num));
}

function isNonFobIncoterms(incoterms: string): boolean {
  const trimmed = incoterms.trim();
  if (!trimmed) return false;
  return !/^FOB(\b|\s|$)/i.test(trimmed);
}

function findUncertainMatch(
  uncertainFields: UncertainField[],
  candidates: string[],
): UncertainField | undefined {
  const normalizedCandidates = candidates.map((c) => c.toLowerCase());
  return uncertainFields.find((uf) => {
    const f = uf.field.trim().toLowerCase();
    return normalizedCandidates.includes(f);
  });
}

function validatePositiveUnitPrice(raw: string): boolean {
  if (!/^\d+(\.\d{1,4})?$/.test(raw)) return false;
  const [intPart, fracPart = ""] = raw.split(".");
  const scaled =
    BigInt(intPart) * 10000n + BigInt(fracPart.padEnd(4, "0"));
  // Must be > 0 and <= 9,999,999,999.99 (NUMERIC(12,2) max)
  return scaled > 0n && scaled <= 99999999999900n;
}

function normalizeDateInput(value: unknown): string {
  const str = asString(value).trim();
  if (!str) return "";
  const isoDateMatch = str.match(/^(\d{4}-\d{2}-\d{2})/);
  return isoDateMatch ? isoDateMatch[1] : str;
}

function isValidIsoDate(raw: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return false;
  const [y, m, d] = raw.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return (
    dt.getUTCFullYear() === y &&
    dt.getUTCMonth() === m - 1 &&
    dt.getUTCDate() === d
  );
}

function buildRfqForm(extractedData: Record<string, unknown> | null): RfqFormState {
  const data = asRecord(extractedData);
  const rawItems = Array.isArray(data.items) ? data.items : [];
  const items: RfqItemFormRow[] = rawItems.map((entry, idx) => {
    const rec = asRecord(entry);
    return {
      line_no: Number(rec.line_no) || idx + 1,
      extracted_part_number: asString(
        rec.extracted_part_number ?? rec.part_number,
      ),
      raw_description: asString(
        rec.raw_description ?? rec.description ?? rec.product_name,
      ),
      quantity:
        rec.quantity !== null && rec.quantity !== undefined
          ? String(rec.quantity)
          : "",
      unit: asString(rec.unit) || "EA",
    };
  });

  return {
    customer_name: asString(data.customer_name),
    contact_email: asString(data.contact_email),
    incoterms: asString(data.incoterms),
    port_of_discharge: asString(data.port_of_discharge),
    requested_delivery_text: asString(data.requested_delivery_text),
    requested_delivery_days:
      data.requested_delivery_days !== null &&
      data.requested_delivery_days !== undefined
        ? String(data.requested_delivery_days)
        : "",
    items,
  };
}

function buildQuoteForm(
  extractedData: Record<string, unknown> | null,
): QuoteFormState {
  const data = asRecord(extractedData);
  const rawItems = Array.isArray(data.items) ? data.items : [];
  const items: QuoteItemFormRow[] = rawItems.map((entry, idx) => {
    const rec = asRecord(entry);
    return {
      line_no: Number(rec.line_no) || idx + 1,
      extracted_part_number: asString(
        rec.extracted_part_number ?? rec.part_number,
      ),
      raw_description: asString(
        rec.raw_description ?? rec.description ?? rec.product_name,
      ),
      quantity:
        rec.quantity !== null && rec.quantity !== undefined
          ? String(rec.quantity)
          : "",
      unit_price:
        rec.unit_price !== null && rec.unit_price !== undefined
          ? String(rec.unit_price)
          : "",
      quoted_origin: asString(rec.quoted_origin ?? rec.origin_country),
      lead_time_days:
        rec.lead_time_days !== null && rec.lead_time_days !== undefined
          ? String(rec.lead_time_days)
          : "",
    };
  });

  return {
    supplier_name: asString(data.supplier_name),
    erp_supplier_code: asString(data.erp_supplier_code ?? data.supplier_code),
    currency: "USD",
    lead_time_days:
      data.lead_time_days !== null && data.lead_time_days !== undefined
        ? String(data.lead_time_days)
        : "",
    valid_until: normalizeDateInput(data.valid_until),
    items,
  };
}

function DocumentTypeBadge({ type }: { type: DocumentType }) {
  if (type === "CUSTOMER_RFQ") {
    return (
      <span className="inline-flex items-center rounded-md border border-sky-200 bg-sky-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-sky-700">
        CUSTOMER_RFQ
      </span>
    );
  }
  if (type === "SUPPLIER_QUOTE") {
    return (
      <span className="inline-flex items-center rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-indigo-700">
        SUPPLIER_QUOTE
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded-md border border-violet-200 bg-violet-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-violet-700">
      KNOWLEDGE_DOC
    </span>
  );
}

function ExtractionMethodBadge({
  method,
}: {
  method: ExtractionMethod | null | undefined;
}) {
  if (!method) {
    return (
      <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] font-medium text-slate-500">
        N/A
      </span>
    );
  }
  const styleMap: Record<ExtractionMethod, string> = {
    PYMUPDF: "border-emerald-200 bg-emerald-50 text-emerald-700",
    TESSERACT_OCR: "border-amber-200 bg-amber-50 text-amber-800",
    OPENPYXL: "border-teal-200 bg-teal-50 text-teal-700",
    PLAIN_TEXT: "border-slate-200 bg-slate-100 text-slate-700",
  };
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 font-mono text-[11px] font-semibold ${styleMap[method]}`}
    >
      {method}
    </span>
  );
}

function ReviewStatusBadge({ status }: { status: ReviewStatus }) {
  if (status === "CONFIRMED") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
        <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
        CONFIRMED
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800">
      <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
      PENDING_REVIEW
    </span>
  );
}

function formatError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    return `${err.code}: ${err.message}`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

export function OcrReviewModal({
  documentId,
  onClose,
  onReviewed,
  onUpdated,
}: OcrReviewModalProps) {
  const [detail, setDetail] = useState<DocumentDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [modalError, setModalError] = useState<string | null>(null);
  const [modalNotice, setModalNotice] = useState<string | null>(null);

  const [reanalyzing, setReanalyzing] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const [rfqForm, setRfqForm] = useState<RfqFormState>(() => buildRfqForm(null));
  const [quoteForm, setQuoteForm] = useState<QuoteFormState>(() =>
    buildQuoteForm(null),
  );
  const [reviewNotes, setReviewNotes] = useState("");

  const hydrateForms = useCallback((doc: DocumentDetailResponse) => {
    if (doc.document_type === "CUSTOMER_RFQ") {
      setRfqForm(buildRfqForm(doc.extracted_data));
    } else if (doc.document_type === "SUPPLIER_QUOTE") {
      setQuoteForm(buildQuoteForm(doc.extracted_data));
    }
  }, []);

  const loadDetail = useCallback(async () => {
    setLoading(true);
    setModalError(null);
    try {
      const data = await apiFetch<DocumentDetailResponse>(
        `/api/v1/documents/${documentId}`,
      );
      setDetail(data);
      hydrateForms(data);
    } catch (err) {
      setModalError(
        formatError(err, "문서 상세 정보를 불러오지 못했습니다."),
      );
    } finally {
      setLoading(false);
    }
  }, [documentId, hydrateForms]);

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !submitting && !reanalyzing) {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose, reanalyzing, submitting]);

  const uncertainFields = normalizeUncertainFields(detail?.uncertain_fields);
  const missingFields = Array.isArray(detail?.missing_fields)
    ? detail.missing_fields
    : [];
  const unmatchedPartNumbers =
    detail?.document_type === "CUSTOMER_RFQ" &&
    Array.isArray(detail.unmatched_part_numbers)
      ? detail.unmatched_part_numbers
          .map((pn) => (typeof pn === "string" ? pn.trim() : ""))
          .filter((pn) => pn.length > 0)
      : [];
  const unmatchedPartNumberSet = new Set(
    unmatchedPartNumbers.map((pn) => pn.toUpperCase()),
  );
  const confidenceNum = parseConfidence(detail?.ocr_confidence);
  const isConfidenceWarning =
    typeof detail?.is_uncertain === "boolean"
      ? detail.is_uncertain
      : confidenceNum !== null && confidenceNum < 70;

  const inputBaseClass =
    "w-full rounded-lg border px-3 py-1.5 text-xs text-slate-900 shadow-sm transition focus:outline-none focus:ring-2";
  const normalInputClass =
    "border-slate-300 bg-white focus:border-sky-500 focus:ring-sky-100";
  const uncertainInputClass =
    "bg-amber-50 border-amber-400 focus:border-amber-500 focus:ring-amber-200";

  function fieldInputClass(candidates: string[]): {
    className: string;
    uncertain: UncertainField | undefined;
  } {
    const match = findUncertainMatch(uncertainFields, candidates);
    return {
      className: `${inputBaseClass} ${match ? uncertainInputClass : normalInputClass}`,
      uncertain: match,
    };
  }

  function cellInputClass(
    rowIndex: number,
    fieldNames: string[],
    highlightWarning = false,
  ): {
    className: string;
    uncertain: UncertainField | undefined;
  } {
    const candidates: string[] = [
      `items[${rowIndex}]`,
      `items.${rowIndex}`,
    ];
    for (const name of fieldNames) {
      candidates.push(
        `items[${rowIndex}].${name}`,
        `items.${rowIndex}.${name}`,
        `item_${rowIndex + 1}.${name}`,
        `line_${rowIndex + 1}.${name}`,
      );
    }
    const match = findUncertainMatch(uncertainFields, candidates);
    const isHighlighted = Boolean(match) || highlightWarning;
    return {
      className: `w-full rounded border px-2 py-1 text-xs text-slate-900 focus:outline-none focus:ring-1 ${
        isHighlighted
          ? "bg-amber-50 border-amber-400 focus:border-amber-500 focus:ring-amber-200"
          : "border-slate-200 bg-white focus:border-sky-500 focus:ring-sky-100"
      }`,
      uncertain: match,
    };
  }

  async function handleDownloadOriginal() {
    if (!detail) return;
    setDownloading(true);
    setModalError(null);
    try {
      await apiDownloadBlob(
        `/api/v1/documents/${detail.document_id}/download`,
        detail.file_name,
      );
    } catch (err) {
      setModalError(formatError(err, "원본 파일 다운로드에 실패했습니다."));
    } finally {
      setDownloading(false);
    }
  }

  async function handleReanalyze() {
    if (!detail) return;
    setReanalyzing(true);
    setModalError(null);
    setModalNotice(null);
    try {
      const updated = await apiFetch<DocumentDetailResponse>(
        `/api/v1/documents/${detail.document_id}/analyze`,
        { method: "POST" },
      );
      setDetail(updated);
      hydrateForms(updated);
      setModalNotice(
        "OCR 및 구조화 추출을 재실행했습니다. 변경된 필드를 검토해 주세요.",
      );
      onUpdated?.(updated);
    } catch (err) {
      setModalError(formatError(err, "문서 재분석 실행에 실패했습니다."));
    } finally {
      setReanalyzing(false);
    }
  }

  function handleAddRfqRow() {
    setRfqForm((prev) => ({
      ...prev,
      items: [
        ...prev.items,
        {
          line_no: prev.items.length + 1,
          extracted_part_number: "",
          raw_description: "",
          quantity: "1",
          unit: "EA",
        },
      ],
    }));
  }

  function handleRemoveRfqRow(idx: number) {
    setRfqForm((prev) => ({
      ...prev,
      items: prev.items
        .filter((_, i) => i !== idx)
        .map((row, newIdx) => ({ ...row, line_no: newIdx + 1 })),
    }));
  }

  function handleAddQuoteRow() {
    setQuoteForm((prev) => ({
      ...prev,
      items: [
        ...prev.items,
        {
          line_no: prev.items.length + 1,
          extracted_part_number: "",
          raw_description: "",
          quantity: "1",
          unit_price: "",
          quoted_origin: "",
          lead_time_days: "",
        },
      ],
    }));
  }

  function handleRemoveQuoteRow(idx: number) {
    setQuoteForm((prev) => ({
      ...prev,
      items: prev.items
        .filter((_, i) => i !== idx)
        .map((row, newIdx) => ({ ...row, line_no: newIdx + 1 })),
    }));
  }

  async function handleSubmitReview(e: FormEvent) {
    e.preventDefault();
    if (!detail) return;
    setModalError(null);
    setModalNotice(null);

    let payload: DocumentReviewRequest;

    if (detail.document_type === "CUSTOMER_RFQ") {
      const deliveryDaysTrimmed = rfqForm.requested_delivery_days.trim();
      let deliveryDays: number | null = null;
      if (deliveryDaysTrimmed !== "") {
        const parsedDays = Number(deliveryDaysTrimmed);
        if (!Number.isInteger(parsedDays) || parsedDays < 1) {
          setModalError(
            "요청 납기일(requested_delivery_days)은 1 이상의 정수여야 합니다.",
          );
          return;
        }
        deliveryDays = parsedDays;
      }

      if (rfqForm.items.length < 1) {
        setModalError("최소 1개 이상의 요청 품목을 입력해야 합니다.");
        return;
      }

      const validatedItems = [];
      for (let i = 0; i < rfqForm.items.length; i += 1) {
        const row = rfqForm.items[i];
        const desc = row.raw_description.trim();
        if (!desc) {
          setModalError(
            `품목 #${i + 1}의 품명/설명(raw_description)은 필수 입력 항목입니다.`,
          );
          return;
        }
        const qtyTrimmed = row.quantity.trim();
        const qty = Number(qtyTrimmed);
        if (qtyTrimmed === "" || !Number.isInteger(qty) || qty < 1) {
          setModalError(
            `품목 #${i + 1}의 수량(quantity)은 1 이상의 정수를 입력해 주세요.`,
          );
          return;
        }
        validatedItems.push({
          line_no: i + 1,
          extracted_part_number: row.extracted_part_number.trim() || null,
          raw_description: desc,
          quantity: qty,
          unit: row.unit.trim() || "EA",
        });
      }

      const incotermsTrimmed = rfqForm.incoterms.trim();
      payload = {
        confirmed_data: {
          customer_name: rfqForm.customer_name.trim() || null,
          contact_email: rfqForm.contact_email.trim() || null,
          incoterms: incotermsTrimmed || null,
          port_of_discharge: rfqForm.port_of_discharge.trim() || null,
          requested_delivery_text:
            rfqForm.requested_delivery_text.trim() || null,
          requested_delivery_days: deliveryDays,
          requires_manual_surcharge: isNonFobIncoterms(incotermsTrimmed),
          items: validatedItems,
        },
        review_notes: reviewNotes.trim() || undefined,
      };
    } else if (detail.document_type === "SUPPLIER_QUOTE") {
      const supplierNameTrimmed = quoteForm.supplier_name.trim();
      if (!supplierNameTrimmed) {
        setModalError("공급업체명(supplier_name)은 필수 입력 항목입니다.");
        return;
      }

      const headerLeadTrimmed = quoteForm.lead_time_days.trim();
      let headerLeadDays: number | null = null;
      if (headerLeadTrimmed !== "") {
        const parsedLead = Number(headerLeadTrimmed);
        if (!Number.isInteger(parsedLead) || parsedLead < 1) {
          setModalError(
            "공급업체 리드타임(lead_time_days)은 1 이상의 정수여야 합니다.",
          );
          return;
        }
        headerLeadDays = parsedLead;
      }

      const validUntilTrimmed = quoteForm.valid_until.trim();
      if (validUntilTrimmed !== "" && !isValidIsoDate(validUntilTrimmed)) {
        setModalError(
          "견적 유효기한(valid_until)은 YYYY-MM-DD 형식의 유효한 날짜여야 합니다.",
        );
        return;
      }

      if (quoteForm.items.length < 1) {
        setModalError("최소 1개 이상의 회신 품목을 입력해야 합니다.");
        return;
      }

      const validatedItems = [];
      for (let i = 0; i < quoteForm.items.length; i += 1) {
        const row = quoteForm.items[i];
        const desc = row.raw_description.trim();
        if (!desc) {
          setModalError(
            `품목 #${i + 1}의 품명/설명(raw_description)은 필수 입력 항목입니다.`,
          );
          return;
        }
        const qtyTrimmed = row.quantity.trim();
        const qty = Number(qtyTrimmed);
        if (qtyTrimmed === "" || !Number.isInteger(qty) || qty < 1) {
          setModalError(
            `품목 #${i + 1}의 수량(quantity)은 1 이상의 정수를 입력해 주세요.`,
          );
          return;
        }
        const unitPriceTrimmed = row.unit_price.trim();
        if (
          unitPriceTrimmed === "" ||
          !validatePositiveUnitPrice(unitPriceTrimmed)
        ) {
          setModalError(
            `품목 #${i + 1}의 단가(unit_price)는 0보다 크고 9,999,999,999.99 이하인 유효한 금액(예: 200.00)이어야 합니다.`,
          );
          return;
        }
        const rowLeadTrimmed = row.lead_time_days.trim();
        let rowLeadDays: number | null = null;
        if (rowLeadTrimmed !== "") {
          const parsedRowLead = Number(rowLeadTrimmed);
          if (!Number.isInteger(parsedRowLead) || parsedRowLead < 1) {
            setModalError(
              `품목 #${i + 1}의 납기일(lead_time_days)은 1 이상의 정수여야 합니다.`,
            );
            return;
          }
          rowLeadDays = parsedRowLead;
        }
        validatedItems.push({
          line_no: i + 1,
          extracted_part_number: row.extracted_part_number.trim() || null,
          raw_description: desc,
          quantity: qty,
          unit_price: unitPriceTrimmed,
          quoted_origin: row.quoted_origin.trim() || null,
          lead_time_days: rowLeadDays,
        });
      }

      const supplierCodeTrimmed = quoteForm.erp_supplier_code.trim();
      payload = {
        confirmed_data: {
          supplier_name: supplierNameTrimmed,
          erp_supplier_code: supplierCodeTrimmed || null,
          currency: "USD",
          lead_time_days: headerLeadDays,
          valid_until: validUntilTrimmed || null,
          items: validatedItems,
        },
        review_notes: reviewNotes.trim() || undefined,
        erp_supplier_code: supplierCodeTrimmed || undefined,
      };
    } else {
      payload = {
        confirmed_data: detail.extracted_data ?? {},
        review_notes: reviewNotes.trim() || undefined,
      };
    }

    setSubmitting(true);
    try {
      const result = await apiFetch<DocumentReviewResponse>(
        `/api/v1/documents/${detail.document_id}/review`,
        {
          method: "PATCH",
          body: payload,
        },
      );
      onReviewed?.(result);
      onClose();
    } catch (err) {
      setModalError(formatError(err, "문서 검토 확정 저장에 실패했습니다."));
    } finally {
      setSubmitting(false);
    }
  }

  const nonFobWarning =
    detail?.document_type === "CUSTOMER_RFQ" &&
    isNonFobIncoterms(rfqForm.incoterms);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/55 p-3 sm:p-5 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="ocr-review-modal-title"
      onClick={() => {
        if (!submitting && !reanalyzing) {
          onClose();
        }
      }}
    >
      <div
        className="flex max-h-[92vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Modal Header */}
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 bg-slate-50/90 px-5 py-4">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <FileText className="h-4 w-4 shrink-0 text-sky-600" />
              <h2
                id="ocr-review-modal-title"
                className="truncate text-sm font-bold text-slate-900 sm:text-base"
                title={detail?.file_name || `Document #${documentId}`}
              >
                {detail?.file_name || `문서 #${documentId} 불러오는 중...`}
              </h2>
              {detail && (
                <>
                  <DocumentTypeBadge type={detail.document_type} />
                  <ExtractionMethodBadge method={detail.extraction_method} />
                  <ReviewStatusBadge status={detail.review_status} />
                  {detail.case_no && (
                    <span className="inline-flex items-center rounded-md border border-slate-300 bg-white px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-700">
                      {detail.case_no}
                    </span>
                  )}
                </>
              )}
            </div>

            {detail && (
              <div className="flex flex-wrap items-center gap-4 text-[11px] text-slate-500">
                <span className="font-mono">
                  ID: #{detail.document_id} · {formatFileSize(detail.file_size_bytes)}
                </span>
                <span className="font-mono" title={detail.file_hash_sha256}>
                  SHA-256: {detail.file_hash_sha256.slice(0, 12)}…
                </span>

                {/* OCR Confidence Meter */}
                <div
                  className={`inline-flex items-center gap-2 rounded-full border px-2.5 py-0.5 ${
                    isConfidenceWarning
                      ? "border-amber-300 bg-amber-50 text-amber-800"
                      : "border-emerald-200 bg-emerald-50 text-emerald-800"
                  }`}
                >
                  <span className="font-semibold">OCR 신뢰도</span>
                  <div className="h-1.5 w-20 overflow-hidden rounded-full bg-white/80">
                    <div
                      className={`h-full rounded-full transition-all ${
                        isConfidenceWarning ? "bg-amber-500" : "bg-emerald-500"
                      }`}
                      style={{
                        width: `${confidenceNum !== null ? confidenceNum : 0}%`,
                      }}
                    />
                  </div>
                  <span className="font-mono font-bold tabular-nums">
                    {confidenceNum !== null ? `${confidenceNum.toFixed(2)}%` : "N/A"}
                  </span>
                  {isConfidenceWarning && (
                    <span className="text-[10px] font-semibold text-amber-700">
                      (불확실 · 검토 필요)
                    </span>
                  )}
                </div>
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={onClose}
            disabled={submitting || reanalyzing}
            aria-label="모달 닫기"
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-200/70 hover:text-slate-700 disabled:opacity-50"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Security Alert Banner for Prompt Injection */}
        {detail?.injection_warning && (
          <div className="flex items-start gap-2.5 border-b border-rose-200 bg-rose-50 px-5 py-3 text-xs font-semibold text-rose-800">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
            <span>
              프롬프트 인젝션 의심 지시문 감지 — 문서 내 명령문은 무시되었으며,
              추출된 데이터만 수동 검토 후 확정하세요.
            </span>
          </div>
        )}

        {/* Body */}
        {loading ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-3 py-20 text-xs text-slate-500">
            <Loader2 className="h-7 w-7 animate-spin text-sky-600" />
            <span>문서 추출 원문 및 구조화 데이터를 불러오는 중입니다...</span>
          </div>
        ) : !detail ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-3 p-10 text-center">
            <AlertCircle className="h-8 w-8 text-rose-500" />
            <p className="text-sm font-semibold text-slate-900">
              문서를 불러올 수 없습니다.
            </p>
            {modalError && (
              <p className="max-w-md rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {modalError}
              </p>
            )}
            <button
              type="button"
              onClick={() => void loadDetail()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              다시 시도
            </button>
          </div>
        ) : (
          <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-slate-200 overflow-hidden lg:grid-cols-12 lg:divide-x lg:divide-y-0">
            {/* LEFT COLUMN: Metadata diagnostics + Raw Text Viewer + Actions */}
            <div className="flex min-h-0 flex-col gap-4 overflow-y-auto bg-slate-50/50 p-5 lg:col-span-5">
              {/* Quick Actions */}
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void handleDownloadOriginal()}
                  disabled={downloading}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 shadow-sm transition hover:bg-slate-50 disabled:opacity-50"
                >
                  {downloading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-600" />
                  ) : (
                    <Download className="h-3.5 w-3.5 text-sky-600" />
                  )}
                  원본 파일 다운로드
                </button>
                <button
                  type="button"
                  onClick={() => void handleReanalyze()}
                  disabled={reanalyzing || submitting}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 shadow-sm transition hover:bg-slate-50 disabled:opacity-50"
                >
                  {reanalyzing ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5 text-indigo-600" />
                  )}
                  OCR / AI 재분석
                </button>
              </div>

              {/* Uncertain & Missing Fields Diagnostics */}
              <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-3.5 shadow-sm">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-bold text-slate-800">
                    추출 품질 진단 (불확실 · 누락 필드)
                  </h3>
                  {uncertainFields.length === 0 && missingFields.length === 0 && (
                    <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-700">
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      이상 없음
                    </span>
                  )}
                </div>

                {missingFields.length > 0 && (
                  <div className="space-y-1.5">
                    <p className="text-[11px] font-semibold text-slate-600">
                      누락 필드 (`missing_fields`)
                    </p>
                    <div className="flex flex-wrap gap-1.5">
                      {missingFields.map((field) => (
                        <span
                          key={field}
                          className="inline-flex items-center rounded border border-slate-300 bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-medium text-slate-700"
                        >
                          {field}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {uncertainFields.length > 0 && (
                  <div className="space-y-1.5">
                    <p className="flex items-center gap-1 text-[11px] font-semibold text-amber-800">
                      <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
                      불확실 필드 (`uncertain_fields` — 우측 폼 노란색 하이라이트)
                    </p>
                    <ul className="space-y-1.5">
                      {uncertainFields.map((uf, idx) => (
                        <li
                          key={`${uf.field}-${idx}`}
                          className="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900"
                        >
                          <span className="font-mono font-bold text-amber-950">
                            {uf.field}
                          </span>
                          <span className="mx-1.5 text-amber-400">·</span>
                          <span>{uf.reason}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {uncertainFields.length === 0 &&
                  missingFields.length === 0 && (
                    <p className="text-[11px] text-slate-500">
                      감지된 누락 또는 불확실 필드가 없습니다. 우측 구조화 추출
                      항목을 최종 확인 후 확정 저장하세요.
                    </p>
                  )}
              </div>

              {/* Raw Text Viewer */}
              <div className="flex min-h-[240px] flex-1 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
                <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50 px-3.5 py-2">
                  <span className="text-xs font-bold text-slate-800">
                    추출 원문 (`raw_text`)
                  </span>
                  <span className="font-mono text-[10px] text-slate-500">
                    {detail.raw_text
                      ? `${detail.raw_text.length.toLocaleString()} chars`
                      : "0 chars"}
                  </span>
                </div>
                <pre className="flex-1 overflow-auto whitespace-pre-wrap break-words bg-slate-50/40 p-3.5 font-mono text-[11px] leading-relaxed text-slate-800">
                  {detail.raw_text ||
                    "(추출된 원문 텍스트가 없습니다. 필요 시 상단의 'OCR / AI 재분석'을 실행하세요.)"}
                </pre>
              </div>
            </div>

            {/* RIGHT COLUMN: Editable Structured Form */}
            <form
              onSubmit={handleSubmitReview}
              className="flex min-h-0 flex-col overflow-hidden lg:col-span-7"
            >
              <div className="flex-1 space-y-4 overflow-y-auto p-5">
                {/* Modal-scoped Error & Notice Banners (never hidden behind backdrop) */}
                {modalError && (
                  <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                    <div className="flex-1 whitespace-pre-wrap">{modalError}</div>
                    <button
                      type="button"
                      onClick={() => setModalError(null)}
                      className="text-rose-400 hover:text-rose-700"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}

                {modalNotice && (
                  <div className="flex items-start gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-800">
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                    <div className="flex-1">{modalNotice}</div>
                    <button
                      type="button"
                      onClick={() => setModalNotice(null)}
                      className="text-emerald-400 hover:text-emerald-700"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}

                {detail.document_type === "CUSTOMER_RFQ" && (
                  <>
                    <div className="flex items-center justify-between">
                      <div>
                        <h3 className="text-sm font-bold text-slate-900">
                          고객 RFQ 추출 데이터 검수
                        </h3>
                        <p className="text-[11px] text-slate-500">
                          수정 후 확정 저장 시 거래 건(`rfq_cases` /
                          `rfq_case_items`)에 반영됩니다.
                        </p>
                      </div>
                    </div>

                    {/* RFQ Header Fields */}
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      {/* customer_name */}
                      {(() => {
                        const meta = fieldInputClass(["customer_name"]);
                        return (
                          <div>
                            <label className="mb-1 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                              <span>고객사명 (customer_name)</span>
                              {meta.uncertain && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                                  불확실
                                </span>
                              )}
                            </label>
                            <input
                              type="text"
                              value={rfqForm.customer_name}
                              onChange={(e) =>
                                setRfqForm((prev) => ({
                                  ...prev,
                                  customer_name: e.target.value,
                                }))
                              }
                              title={meta.uncertain?.reason}
                              placeholder="예: Ocean Marine Engineering"
                              className={meta.className}
                            />
                          </div>
                        );
                      })()}

                      {/* contact_email */}
                      {(() => {
                        const meta = fieldInputClass(["contact_email"]);
                        return (
                          <div>
                            <label className="mb-1 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                              <span>담당자 이메일 (contact_email)</span>
                              {meta.uncertain && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                                  불확실
                                </span>
                              )}
                            </label>
                            <input
                              type="email"
                              value={rfqForm.contact_email}
                              onChange={(e) =>
                                setRfqForm((prev) => ({
                                  ...prev,
                                  contact_email: e.target.value,
                                }))
                              }
                              title={meta.uncertain?.reason}
                              placeholder="procurement@example.com"
                              className={meta.className}
                            />
                          </div>
                        );
                      })()}

                      {/* incoterms */}
                      {(() => {
                        const meta = fieldInputClass(["incoterms"]);
                        return (
                          <div>
                            <label className="mb-1 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                              <span>인코텀즈 (incoterms)</span>
                              {meta.uncertain && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                                  불확실
                                </span>
                              )}
                            </label>
                            <input
                              type="text"
                              list="incoterms-suggestions"
                              value={rfqForm.incoterms}
                              onChange={(e) =>
                                setRfqForm((prev) => ({
                                  ...prev,
                                  incoterms: e.target.value,
                                }))
                              }
                              title={meta.uncertain?.reason}
                              placeholder="FOB Busan / CIF Singapore"
                              className={meta.className}
                            />
                            <datalist id="incoterms-suggestions">
                              <option value="FOB Busan" />
                              <option value="FOB Incheon" />
                              <option value="CIF Singapore" />
                              <option value="CFR Singapore" />
                              <option value="EXW Busan" />
                              <option value="DAP" />
                            </datalist>
                          </div>
                        );
                      })()}

                      {/* port_of_discharge */}
                      {(() => {
                        const meta = fieldInputClass(["port_of_discharge"]);
                        return (
                          <div>
                            <label className="mb-1 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                              <span>도착항 (port_of_discharge)</span>
                              {meta.uncertain && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                                  불확실
                                </span>
                              )}
                            </label>
                            <input
                              type="text"
                              value={rfqForm.port_of_discharge}
                              onChange={(e) =>
                                setRfqForm((prev) => ({
                                  ...prev,
                                  port_of_discharge: e.target.value,
                                }))
                              }
                              title={meta.uncertain?.reason}
                              placeholder="예: Singapore"
                              className={meta.className}
                            />
                          </div>
                        );
                      })()}

                      {/* requested_delivery_days */}
                      {(() => {
                        const meta = fieldInputClass([
                          "requested_delivery_days",
                        ]);
                        return (
                          <div>
                            <label className="mb-1 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                              <span>요청 납기 (일 / days)</span>
                              {meta.uncertain && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                                  불확실
                                </span>
                              )}
                            </label>
                            <input
                              type="number"
                              min={1}
                              step={1}
                              value={rfqForm.requested_delivery_days}
                              onChange={(e) =>
                                setRfqForm((prev) => ({
                                  ...prev,
                                  requested_delivery_days: e.target.value,
                                }))
                              }
                              title={meta.uncertain?.reason}
                              placeholder="예: 42"
                              className={`${meta.className} tabular-nums`}
                            />
                          </div>
                        );
                      })()}

                      {/* requested_delivery_text */}
                      {(() => {
                        const meta = fieldInputClass([
                          "requested_delivery_text",
                        ]);
                        return (
                          <div>
                            <label className="mb-1 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                              <span>요청 납기 원문 (requested_delivery_text)</span>
                              {meta.uncertain && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                                  불확실
                                </span>
                              )}
                            </label>
                            <input
                              type="text"
                              value={rfqForm.requested_delivery_text}
                              onChange={(e) =>
                                setRfqForm((prev) => ({
                                  ...prev,
                                  requested_delivery_text: e.target.value,
                                }))
                              }
                              title={meta.uncertain?.reason}
                              placeholder="예: within 6 weeks after order"
                              className={meta.className}
                            />
                          </div>
                        );
                      })()}
                    </div>

                    {/* Live Non-FOB / CIF Manual Surcharge Warning Badge */}
                    {nonFobWarning && (
                      <div className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
                        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                        <div>
                          <span className="font-bold">
                            비-FOB 조건 ({rfqForm.incoterms.trim()}) 수동 부대비용
                            필요 (`requires_manual_surcharge = true`)
                          </span>
                          <p className="mt-0.5 text-[11px] text-amber-800">
                            CIF 등 운임·보험료가 발생하는 조건은 자동 계산되지
                            않습니다. 견적 단계에서 담당자가 부대비용
                            (`surcharge_amount`)을 수동 입력 후 확정해야 합니다.
                          </p>
                        </div>
                      </div>
                    )}

                    {/* Unmatched Part Numbers Banner */}
                    {unmatchedPartNumbers.length > 0 && (
                      <div className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
                        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                        <div className="flex-1 leading-relaxed">
                          <span className="font-bold">
                            DB 미등록/불일치 품번:{" "}
                            <span className="font-mono">
                              {unmatchedPartNumbers.join(", ")}
                            </span>
                          </span>
                          <span className="text-amber-800">
                            {" "}
                            — 검토 후 확정하거나 AI 업무처리에서 유사 품목 후보를
                            선택하세요.
                          </span>
                        </div>
                      </div>
                    )}

                    {/* RFQ Items Table */}
                    <div className="space-y-2">
                      <div className="flex items-center justify-between">
                        <h4 className="text-xs font-bold text-slate-800">
                          요청 품목 목록 (`items` · {rfqForm.items.length}건)
                        </h4>
                        <button
                          type="button"
                          onClick={handleAddRfqRow}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          <Plus className="h-3 w-3" />
                          품목 행 추가
                        </button>
                      </div>

                      <div className="overflow-x-auto rounded-lg border border-slate-200">
                        <table className="whitespace-nowrap min-w-full divide-y divide-slate-200 text-xs">
                          <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                            <tr>
                              <th className="w-10 px-2 py-2 text-center">#</th>
                              <th className="w-44 px-2 py-2 text-left">
                                품목번호
                              </th>
                              <th className="px-2 py-2 text-left">품명 / 설명</th>
                              <th className="w-20 px-2 py-2 text-right">수량</th>
                              <th className="w-20 px-2 py-2 text-left">단위</th>
                              <th className="w-10 px-2 py-2 text-center" />
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100 bg-white">
                            {rfqForm.items.length === 0 ? (
                              <tr>
                                <td
                                  colSpan={6}
                                  className="px-3 py-6 text-center text-[11px] text-slate-400"
                                >
                                  추출된 품목이 없습니다. &ldquo;품목 행 추가&rdquo;를
                                  눌러 직접 입력할 수 있습니다.
                                </td>
                              </tr>
                            ) : (
                              rfqForm.items.map((row, idx) => {
                                const normalizedPartNo =
                                  row.extracted_part_number.trim().toUpperCase();
                                const isUnmatchedPart =
                                  normalizedPartNo.length > 0 &&
                                  unmatchedPartNumberSet.has(normalizedPartNo);
                                const partCell = cellInputClass(
                                  idx,
                                  ["extracted_part_number", "part_number"],
                                  isUnmatchedPart,
                                );
                                const descCell = cellInputClass(idx, [
                                  "raw_description",
                                  "description",
                                ]);
                                const qtyCell = cellInputClass(idx, ["quantity"]);
                                const unitCell = cellInputClass(idx, ["unit"]);

                                return (
                                  <tr key={idx} className="hover:bg-slate-50/50">
                                    <td className="px-2 py-1.5 text-center font-mono text-[11px] text-slate-500">
                                      {idx + 1}
                                    </td>
                                    <td className="px-2 py-1.5">
                                      <div className="flex items-center gap-1.5">
                                        <input
                                          type="text"
                                          value={row.extracted_part_number}
                                          onChange={(e) =>
                                            setRfqForm((prev) => ({
                                              ...prev,
                                              items: prev.items.map((it, i) =>
                                                i === idx
                                                  ? {
                                                      ...it,
                                                      extracted_part_number:
                                                        e.target.value,
                                                    }
                                                  : it,
                                              ),
                                            }))
                                          }
                                          title={
                                            partCell.uncertain?.reason ||
                                            (isUnmatchedPart
                                              ? "DB 미등록/불일치 품번 — 검토 후 확정하거나 AI 업무처리에서 유사 품목 후보를 선택하세요."
                                              : undefined)
                                          }
                                          placeholder="HP-200"
                                          className={`${partCell.className} min-w-0 flex-1 font-mono`}
                                        />
                                        {isUnmatchedPart && (
                                          <span
                                            className="shrink-0 rounded border border-amber-300 bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800"
                                            title="DB 미등록/불일치 품번"
                                          >
                                            미매칭
                                          </span>
                                        )}
                                      </div>
                                    </td>
                                    <td className="px-2 py-1.5">
                                      <input
                                        type="text"
                                        value={row.raw_description}
                                        onChange={(e) =>
                                          setRfqForm((prev) => ({
                                            ...prev,
                                            items: prev.items.map((it, i) =>
                                              i === idx
                                                ? {
                                                    ...it,
                                                    raw_description:
                                                      e.target.value,
                                                  }
                                                : it,
                                            ),
                                          }))
                                        }
                                        title={descCell.uncertain?.reason}
                                        placeholder="Hydraulic Pump HP-200"
                                        className={descCell.className}
                                      />
                                    </td>
                                    <td className="px-2 py-1.5">
                                      <input
                                        type="number"
                                        min={1}
                                        step={1}
                                        value={row.quantity}
                                        onChange={(e) =>
                                          setRfqForm((prev) => ({
                                            ...prev,
                                            items: prev.items.map((it, i) =>
                                              i === idx
                                                ? {
                                                    ...it,
                                                    quantity: e.target.value,
                                                  }
                                                : it,
                                            ),
                                          }))
                                        }
                                        title={qtyCell.uncertain?.reason}
                                        placeholder="필수"
                                        className={`${qtyCell.className} text-right tabular-nums`}
                                      />
                                    </td>
                                    <td className="px-2 py-1.5">
                                      <input
                                        type="text"
                                        value={row.unit}
                                        onChange={(e) =>
                                          setRfqForm((prev) => ({
                                            ...prev,
                                            items: prev.items.map((it, i) =>
                                              i === idx
                                                ? { ...it, unit: e.target.value }
                                                : it,
                                            ),
                                          }))
                                        }
                                        title={unitCell.uncertain?.reason}
                                        placeholder="EA"
                                        className={unitCell.className}
                                      />
                                    </td>
                                    <td className="px-2 py-1.5 text-center">
                                      <button
                                        type="button"
                                        onClick={() => handleRemoveRfqRow(idx)}
                                        aria-label={`품목 ${idx + 1} 삭제`}
                                        className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                                      >
                                        <Trash2 className="h-3.5 w-3.5" />
                                      </button>
                                    </td>
                                  </tr>
                                );
                              })
                            )}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  </>
                )}

                {detail.document_type === "SUPPLIER_QUOTE" && (
                  <>
                    <div>
                      <h3 className="text-sm font-bold text-slate-900">
                        공급업체 회신 견적 검수
                      </h3>
                      <p className="text-[11px] text-slate-500">
                        단가(USD)·납기(`lead_time_days`)·원산지(`quoted_origin`)를
                        검토해 확정 저장합니다. 통화는 USD 단일 고정입니다.
                      </p>
                    </div>

                    {/* Supplier Quote Header Fields */}
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      {/* supplier_name */}
                      {(() => {
                        const meta = fieldInputClass(["supplier_name"]);
                        return (
                          <div>
                            <label className="mb-1 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                              <span>공급업체명 (supplier_name)</span>
                              {meta.uncertain && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                                  불확실
                                </span>
                              )}
                            </label>
                            <input
                              type="text"
                              value={quoteForm.supplier_name}
                              onChange={(e) =>
                                setQuoteForm((prev) => ({
                                  ...prev,
                                  supplier_name: e.target.value,
                                }))
                              }
                              title={meta.uncertain?.reason}
                              placeholder="예: Demo Parts Supplier"
                              className={meta.className}
                            />
                          </div>
                        );
                      })()}

                      {/* erp_supplier_code */}
                      {(() => {
                        const meta = fieldInputClass([
                          "erp_supplier_code",
                          "supplier_code",
                        ]);
                        return (
                          <div>
                            <label className="mb-1 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                              <span>ERP 공급업체 코드 (erp_supplier_code)</span>
                              {meta.uncertain && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                                  불확실
                                </span>
                              )}
                            </label>
                            <input
                              type="text"
                              value={quoteForm.erp_supplier_code}
                              onChange={(e) =>
                                setQuoteForm((prev) => ({
                                  ...prev,
                                  erp_supplier_code: e.target.value,
                                }))
                              }
                              title={meta.uncertain?.reason}
                              placeholder="예: SUP-001"
                              className={`${meta.className} font-mono`}
                            />
                          </div>
                        );
                      })()}

                      {/* currency (USD read-only) */}
                      <div>
                        <label className="mb-1 flex items-center gap-1 text-[11px] font-semibold text-slate-700">
                          <span>통화 (currency)</span>
                          <Lock className="h-3 w-3 text-slate-400" />
                          <span className="text-[10px] font-normal text-slate-400">
                            USD 고정
                          </span>
                        </label>
                        <input
                          type="text"
                          value="USD"
                          readOnly
                          disabled
                          className="w-full cursor-not-allowed rounded-lg border border-slate-200 bg-slate-100 px-3 py-1.5 font-mono text-xs font-semibold text-slate-600"
                        />
                      </div>

                      {/* lead_time_days */}
                      {(() => {
                        const meta = fieldInputClass(["lead_time_days"]);
                        return (
                          <div>
                            <label className="mb-1 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                              <span>전체 리드타임 (lead_time_days)</span>
                              {meta.uncertain && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                                  불확실
                                </span>
                              )}
                            </label>
                            <input
                              type="number"
                              min={1}
                              step={1}
                              value={quoteForm.lead_time_days}
                              onChange={(e) =>
                                setQuoteForm((prev) => ({
                                  ...prev,
                                  lead_time_days: e.target.value,
                                }))
                              }
                              title={meta.uncertain?.reason}
                              placeholder="예: 21"
                              className={`${meta.className} tabular-nums`}
                            />
                          </div>
                        );
                      })()}

                      {/* valid_until */}
                      {(() => {
                        const meta = fieldInputClass(["valid_until"]);
                        return (
                          <div>
                            <label className="mb-1 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                              <span>견적 유효기한 (valid_until)</span>
                              {meta.uncertain && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                                  불확실
                                </span>
                              )}
                            </label>
                            <input
                              type="date"
                              value={quoteForm.valid_until}
                              onChange={(e) =>
                                setQuoteForm((prev) => ({
                                  ...prev,
                                  valid_until: e.target.value,
                                }))
                              }
                              title={meta.uncertain?.reason}
                              className={`${meta.className} font-mono`}
                            />
                          </div>
                        );
                      })()}
                    </div>

                    {/* Supplier Quote Items Table */}
                    <div className="space-y-2">
                      <div className="flex items-center justify-between">
                        <h4 className="text-xs font-bold text-slate-800">
                          회신 품목 내역 (`items` · {quoteForm.items.length}건)
                        </h4>
                        <button
                          type="button"
                          onClick={handleAddQuoteRow}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          <Plus className="h-3 w-3" />
                          품목 행 추가
                        </button>
                      </div>

                      <div className="overflow-x-auto rounded-lg border border-slate-200">
                        <table className="whitespace-nowrap min-w-full divide-y divide-slate-200 text-xs">
                          <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                            <tr>
                              <th className="w-8 px-1.5 py-2 text-center">#</th>
                              <th className="w-24 px-1.5 py-2 text-left">
                                품목번호
                              </th>
                              <th className="min-w-[130px] px-1.5 py-2 text-left">
                                품명 / 설명
                              </th>
                              <th className="w-16 px-1.5 py-2 text-right">수량</th>
                              <th className="w-24 px-1.5 py-2 text-right">
                                단가 (USD)
                              </th>
                              <th className="w-28 px-1.5 py-2 text-left">
                                회신 원산지
                              </th>
                              <th className="w-16 px-1.5 py-2 text-right">
                                납기(일)
                              </th>
                              <th className="w-8 px-1.5 py-2 text-center" />
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100 bg-white">
                            {quoteForm.items.length === 0 ? (
                              <tr>
                                <td
                                  colSpan={8}
                                  className="px-3 py-6 text-center text-[11px] text-slate-400"
                                >
                                  추출된 회신 품목이 없습니다. &ldquo;품목 행
                                  추가&rdquo;를 눌러 입력할 수 있습니다.
                                </td>
                              </tr>
                            ) : (
                              quoteForm.items.map((row, idx) => {
                                const partCell = cellInputClass(idx, [
                                  "extracted_part_number",
                                  "part_number",
                                ]);
                                const descCell = cellInputClass(idx, [
                                  "raw_description",
                                  "description",
                                ]);
                                const qtyCell = cellInputClass(idx, ["quantity"]);
                                const priceCell = cellInputClass(idx, [
                                  "unit_price",
                                ]);
                                const originCell = cellInputClass(idx, [
                                  "quoted_origin",
                                  "origin_country",
                                ]);
                                const leadCell = cellInputClass(idx, [
                                  "lead_time_days",
                                ]);

                                return (
                                  <tr key={idx} className="hover:bg-slate-50/50">
                                    <td className="px-1.5 py-1.5 text-center font-mono text-[11px] text-slate-500">
                                      {idx + 1}
                                    </td>
                                    <td className="px-1.5 py-1.5">
                                      <input
                                        type="text"
                                        value={row.extracted_part_number}
                                        onChange={(e) =>
                                          setQuoteForm((prev) => ({
                                            ...prev,
                                            items: prev.items.map((it, i) =>
                                              i === idx
                                                ? {
                                                    ...it,
                                                    extracted_part_number:
                                                      e.target.value,
                                                  }
                                                : it,
                                            ),
                                          }))
                                        }
                                        title={partCell.uncertain?.reason}
                                        placeholder="HP-200"
                                        className={`${partCell.className} font-mono`}
                                      />
                                    </td>
                                    <td className="px-1.5 py-1.5">
                                      <input
                                        type="text"
                                        value={row.raw_description}
                                        onChange={(e) =>
                                          setQuoteForm((prev) => ({
                                            ...prev,
                                            items: prev.items.map((it, i) =>
                                              i === idx
                                                ? {
                                                    ...it,
                                                    raw_description:
                                                      e.target.value,
                                                  }
                                                : it,
                                            ),
                                          }))
                                        }
                                        title={descCell.uncertain?.reason}
                                        placeholder="Hydraulic Pump"
                                        className={descCell.className}
                                      />
                                    </td>
                                    <td className="px-1.5 py-1.5">
                                      <input
                                        type="number"
                                        min={1}
                                        step={1}
                                        value={row.quantity}
                                        onChange={(e) =>
                                          setQuoteForm((prev) => ({
                                            ...prev,
                                            items: prev.items.map((it, i) =>
                                              i === idx
                                                ? {
                                                    ...it,
                                                    quantity: e.target.value,
                                                  }
                                                : it,
                                            ),
                                          }))
                                        }
                                        title={qtyCell.uncertain?.reason}
                                        placeholder="필수"
                                        className={`${qtyCell.className} text-right tabular-nums`}
                                      />
                                    </td>
                                    <td className="px-1.5 py-1.5">
                                      <input
                                        type="text"
                                        inputMode="decimal"
                                        value={row.unit_price}
                                        onChange={(e) =>
                                          setQuoteForm((prev) => ({
                                            ...prev,
                                            items: prev.items.map((it, i) =>
                                              i === idx
                                                ? {
                                                    ...it,
                                                    unit_price: e.target.value,
                                                  }
                                                : it,
                                            ),
                                          }))
                                        }
                                        title={priceCell.uncertain?.reason}
                                        placeholder="200.00"
                                        className={`${priceCell.className} text-right font-mono tabular-nums`}
                                      />
                                    </td>
                                    <td className="px-1.5 py-1.5">
                                      <input
                                        type="text"
                                        value={row.quoted_origin}
                                        onChange={(e) =>
                                          setQuoteForm((prev) => ({
                                            ...prev,
                                            items: prev.items.map((it, i) =>
                                              i === idx
                                                ? {
                                                    ...it,
                                                    quoted_origin:
                                                      e.target.value,
                                                  }
                                                : it,
                                            ),
                                          }))
                                        }
                                        title={originCell.uncertain?.reason}
                                        placeholder="Japan"
                                        className={originCell.className}
                                      />
                                    </td>
                                    <td className="px-1.5 py-1.5">
                                      <input
                                        type="number"
                                        min={1}
                                        step={1}
                                        value={row.lead_time_days}
                                        onChange={(e) =>
                                          setQuoteForm((prev) => ({
                                            ...prev,
                                            items: prev.items.map((it, i) =>
                                              i === idx
                                                ? {
                                                    ...it,
                                                    lead_time_days:
                                                      e.target.value,
                                                  }
                                                : it,
                                            ),
                                          }))
                                        }
                                        title={leadCell.uncertain?.reason}
                                        placeholder="21"
                                        className={`${leadCell.className} text-right tabular-nums`}
                                      />
                                    </td>
                                    <td className="px-1.5 py-1.5 text-center">
                                      <button
                                        type="button"
                                        onClick={() => handleRemoveQuoteRow(idx)}
                                        aria-label={`품목 ${idx + 1} 삭제`}
                                        className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                                      >
                                        <Trash2 className="h-3.5 w-3.5" />
                                      </button>
                                    </td>
                                  </tr>
                                );
                              })
                            )}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  </>
                )}

                {detail.document_type === "KNOWLEDGE_DOC" && (
                  <div className="space-y-2">
                    <h3 className="text-sm font-bold text-slate-900">
                      추출 데이터 미리보기 (KNOWLEDGE_DOC)
                    </h3>
                    <pre className="max-h-72 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] text-slate-700">
                      {JSON.stringify(detail.extracted_data ?? {}, null, 2)}
                    </pre>
                  </div>
                )}

                {/* Review Notes */}
                <div>
                  <label
                    htmlFor="ocr-review-notes"
                    className="mb-1 block text-[11px] font-semibold text-slate-700"
                  >
                    검토 메모 (`review_notes`, 선택)
                  </label>
                  <textarea
                    id="ocr-review-notes"
                    rows={2}
                    value={reviewNotes}
                    onChange={(e) => setReviewNotes(e.target.value)}
                    placeholder="예: 품목번호 및 수량 원본 문서와 일치 확인 완료"
                    className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 shadow-sm focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-100"
                  />
                </div>
              </div>

              {/* Sticky Form Footer */}
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 bg-slate-50/90 px-5 py-3.5">
                <p className="text-[11px] text-slate-500">
                  {detail.review_status === "CONFIRMED"
                    ? "이미 확정된 문서입니다. 수정 후 다시 저장하면 확정 데이터가 갱신됩니다."
                    : "담당자 수동 검토 후 '확정 저장'을 눌러야 거래 데이터로 반영됩니다."}
                </p>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={onClose}
                    disabled={submitting}
                    className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 disabled:opacity-50"
                  >
                    취소
                  </button>
                  <button
                    type="submit"
                    disabled={submitting || reanalyzing}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-slate-800 disabled:opacity-50"
                  >
                    {submitting ? (
                      <>
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        저장 중...
                      </>
                    ) : (
                      <>
                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                        확정 저장
                      </>
                    )}
                  </button>
                </div>
              </div>
            </form>
          </div>
        )}
      </div>
    </div>
  );
}
