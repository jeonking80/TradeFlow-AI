"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  Building2,
  CheckCircle2,
  ExternalLink,
  Factory,
  Info,
  Loader2,
  Lock,
  Package,
  PauseCircle,
  Play,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";

import { formatApiError } from "@/components/cases/helpers";
import { ApiError, apiFetch } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type {
  AgentResumeTriggerSource,
  AgentRunResponse,
  ApproveCustomerRequest,
  CaseDetailResponse,
  ClarificationAnswerRequest,
  ClarificationAnswerResponse,
  ClarificationItem,
  ClarificationType,
  Customer,
  CustomerDetail,
  ErpSupplierListResponse,
  PendingClarificationSummary,
  ProductItem,
  ProductListResponse,
  ResumeAgentRunRequest,
} from "@/lib/types";

interface HumanPauseCardProps {
  run: AgentRunResponse;
  onResumed: (newRun: AgentRunResponse) => void;
  onCaseUpdated?: () => void;
}

interface ProductCandidateOption {
  productId: number;
  partNumber: string;
  productName: string;
  similarityPercent: string | null;
  hsCode: string | null;
  originCountry: string | null;
  registeredSupplierCount: number | null;
}

interface SupplierOption {
  code: string;
  name: string;
  country: string | null;
  leadTimeDays: number | null;
}

const CLARIFICATION_TYPE_LABELS: Record<ClarificationType, string> = {
  NEW_CUSTOMER: "신규 거래처 확인 (NEW_CUSTOMER)",
  PRODUCT_MISMATCH: "품목 불일치 선택 (PRODUCT_MISMATCH)",
  UNREGISTERED_PRICE_OR_SUPPLIER:
    "공급업체·단가 미등록 (UNREGISTERED_PRICE_OR_SUPPLIER)",
  ORIGIN_MISMATCH: "원산지 불일치 확인 (ORIGIN_MISMATCH)",
  INCOTERMS_SURCHARGE: "인코텀즈 부대비용 확인 (INCOTERMS_SURCHARGE)",
  OCR_UNCERTAIN: "OCR 추출 불확실 확인 (OCR_UNCERTAIN)",
  OTHER: "담당자 확인 요청 (OTHER)",
};

function formatSimilarityPercent(raw: unknown): string | null {
  if (raw === null || raw === undefined || raw === "") return null;
  const num = Number(raw);
  if (Number.isNaN(num)) return String(raw);
  const pct = num <= 1 ? num * 100 : num;
  return `${pct.toFixed(1)}%`;
}

function extractProductCandidates(
  options: Array<Record<string, unknown>>,
): ProductCandidateOption[] {
  const result: ProductCandidateOption[] = [];
  for (const opt of options) {
    const rawId = opt.product_cache_id ?? opt.product_id ?? opt.id;
    const productId =
      typeof rawId === "number"
        ? rawId
        : typeof rawId === "string" && /^\d+$/.test(rawId)
          ? Number(rawId)
          : null;
    const partNumber =
      typeof opt.part_number === "string" ? opt.part_number.trim() : "";
    const productName =
      typeof opt.product_name === "string"
        ? opt.product_name.trim()
        : typeof opt.name === "string"
          ? opt.name.trim()
          : partNumber;
    if (productId !== null && (partNumber || productName)) {
      const regCount =
        typeof opt.registered_supplier_count === "number"
          ? opt.registered_supplier_count
          : typeof opt.suppliers_count === "number"
            ? opt.suppliers_count
            : null;
      result.push({
        productId,
        partNumber: partNumber || `#${productId}`,
        productName: productName || partNumber || `Product #${productId}`,
        similarityPercent: formatSimilarityPercent(
          opt.similarity_score ?? opt.similarity,
        ),
        hsCode: typeof opt.hs_code === "string" ? opt.hs_code : null,
        originCountry:
          typeof opt.origin_country === "string" ? opt.origin_country : null,
        registeredSupplierCount: regCount,
      });
    }
  }
  return result;
}

function extractCatalogHints(options: Array<Record<string, unknown>>): string[] {
  const hints: string[] = [];
  for (const opt of options) {
    const parts: string[] = [];
    if (typeof opt.part_number === "string" && opt.part_number.trim()) {
      parts.push(`품목번호: ${opt.part_number.trim()}`);
    }
    if (typeof opt.manufacturer === "string" && opt.manufacturer.trim()) {
      parts.push(`제조사: ${opt.manufacturer.trim()}`);
    }
    if (typeof opt.catalog_hint === "string" && opt.catalog_hint.trim()) {
      parts.push(opt.catalog_hint.trim());
    }
    if (typeof opt.catalog_summary === "string" && opt.catalog_summary.trim()) {
      parts.push(opt.catalog_summary.trim());
    }
    if (typeof opt.excerpt === "string" && opt.excerpt.trim()) {
      parts.push(opt.excerpt.trim());
    }
    if (typeof opt.hint === "string" && opt.hint.trim()) {
      parts.push(opt.hint.trim());
    }
    if (typeof opt.description === "string" && opt.description.trim()) {
      parts.push(opt.description.trim());
    }
    if (typeof opt.source === "string" && opt.source.trim()) {
      parts.push(`출처: ${opt.source.trim()}`);
    }
    if (parts.length > 0) {
      hints.push(parts.join(" · "));
    }
  }
  return hints;
}

function formatResumeError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    if (
      err.status === 503 ||
      err.code === "GEMINI_API_KEY_NOT_CONFIGURED" ||
      err.code === "LLM_NOT_CONFIGURED"
    ) {
      return `Gemini API 키가 설정되지 않아 Agent를 재개할 수 없습니다 (${err.code}). 백엔드 GEMINI_API_KEY 설정을 확인해 주세요.`;
    }
    return `${err.code}: ${err.message}`;
  }
  return formatApiError(err, fallback);
}

export function HumanPauseCard({
  run,
  onResumed,
  onCaseUpdated,
}: HumanPauseCardProps) {
  const { isManager } = useAuth();
  const runId = run.agent_run_id ?? run.id;

  const [caseDetail, setCaseDetail] = useState<CaseDetailResponse | null>(null);
  const [customerDetail, setCustomerDetail] = useState<CustomerDetail | null>(
    null,
  );
  const [supplierOptions, setSupplierOptions] = useState<SupplierOption[]>([]);
  const [fallbackProducts, setFallbackProducts] = useState<
    ProductCandidateOption[]
  >([]);
  const [loadingContext, setLoadingContext] = useState(false);

  // User input states
  const [selectedProductId, setSelectedProductId] = useState<number | null>(
    null,
  );
  const [selectedSupplierCodes, setSelectedSupplierCodes] = useState<string[]>(
    [],
  );
  const [responseNote, setResponseNote] = useState("");
  const [approvingCustomer, setApprovingCustomer] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [cardError, setCardError] = useState<string | null>(null);
  const [cardNotice, setCardNotice] = useState<string | null>(null);

  // Determine the live clarification by combining run.pending_clarification + fresh caseDetail
  const liveClarification:
    | PendingClarificationSummary
    | ClarificationItem
    | null = useMemo(() => {
    const runClar = run.pending_clarification ?? null;
    if (caseDetail) {
      if (runClar) {
        const matched = caseDetail.clarifications.find(
          (c) => c.id === runClar.id,
        );
        if (matched) return matched;
      }
      const pendingOnCase = caseDetail.clarifications.find(
        (c) => c.status === "PENDING",
      );
      if (pendingOnCase) return pendingOnCase;
    }
    return runClar;
  }, [caseDetail, run.pending_clarification]);

  const loadContext = useCallback(async () => {
    if (run.run_status !== "PAUSED") return;
    setLoadingContext(true);
    setCardError(null);

    try {
      let freshCase: CaseDetailResponse | null = null;
      if (run.case_id !== null) {
        try {
          freshCase = await apiFetch<CaseDetailResponse>(
            `/api/v1/cases/${run.case_id}`,
          );
          setCaseDetail(freshCase);
        } catch {
          setCaseDetail(null);
        }
      } else {
        setCaseDetail(null);
      }

      // Determine active clarification type from fresh case or run snapshot
      const clar =
        (run.pending_clarification &&
          freshCase?.clarifications.find(
            (c) => c.id === run.pending_clarification?.id,
          )) ||
        freshCase?.clarifications.find((c) => c.status === "PENDING") ||
        run.pending_clarification ||
        null;

      // Load customer detail for NEW_CUSTOMER
      if (clar?.clarification_type === "NEW_CUSTOMER") {
        let custId: number | null = freshCase?.customer_id ?? null;
        if (!custId && Array.isArray(clar.options_json)) {
          for (const opt of clar.options_json) {
            const rawCid = opt.customer_id ?? opt.id;
            if (typeof rawCid === "number" && rawCid > 0) {
              custId = rawCid;
              break;
            }
          }
        }
        if (custId) {
          try {
            const cust = await apiFetch<CustomerDetail>(
              `/api/v1/customers/${custId}`,
            );
            setCustomerDetail(cust);
          } catch {
            setCustomerDetail(null);
          }
        } else {
          setCustomerDetail(null);
        }
      } else {
        setCustomerDetail(null);
      }

      // Load ERP suppliers for UNREGISTERED_PRICE_OR_SUPPLIER
      if (clar?.clarification_type === "UNREGISTERED_PRICE_OR_SUPPLIER") {
        const merged = new Map<string, SupplierOption>();
        try {
          const supRes = await apiFetch<ErpSupplierListResponse>(
            "/api/v1/erp/suppliers",
          );
          for (const s of supRes.items ?? []) {
            if (s.is_active === false) continue;
            const code = (s.erp_supplier_code || s.supplier_code || "").trim();
            if (!code) continue;
            merged.set(code, {
              code,
              name: s.supplier_name,
              country: s.country ?? null,
              leadTimeDays:
                s.default_lead_time_days ?? s.lead_time_days ?? null,
            });
          }
        } catch {
          // Fallback below via /api/v1/products suppliers_json
        }

        if (merged.size === 0) {
          try {
            const prodRes = await apiFetch<ProductListResponse>(
              "/api/v1/products?page_size=50",
            );
            for (const p of prodRes.items ?? []) {
              for (const s of p.suppliers_json ?? []) {
                const code = (
                  s.erp_supplier_code ||
                  s.supplier_code ||
                  ""
                ).trim();
                if (!code || merged.has(code)) continue;
                merged.set(code, {
                  code,
                  name: s.supplier_name,
                  country: s.country ?? null,
                  leadTimeDays:
                    s.lead_time_days ?? s.default_lead_time_days ?? null,
                });
              }
            }
          } catch {
            // Keep whatever options_json may provide
          }
        }

        // Also check options_json for any suggested supplier entries
        for (const opt of clar.options_json ?? []) {
          const rawCode = opt.erp_supplier_code ?? opt.supplier_code;
          if (typeof rawCode === "string" && rawCode.trim()) {
            const code = rawCode.trim();
            if (!merged.has(code)) {
              merged.set(code, {
                code,
                name:
                  typeof opt.supplier_name === "string"
                    ? opt.supplier_name
                    : code,
                country: typeof opt.country === "string" ? opt.country : null,
                leadTimeDays:
                  typeof opt.lead_time_days === "number"
                    ? opt.lead_time_days
                    : null,
              });
            }
          }
        }

        setSupplierOptions(Array.from(merged.values()));
      } else {
        setSupplierOptions([]);
      }

      // Fallback products list if PRODUCT_MISMATCH has empty options_json
      if (clar?.clarification_type === "PRODUCT_MISMATCH") {
        const parsed = extractProductCandidates(clar.options_json ?? []);
        if (parsed.length > 0) {
          setSelectedProductId(parsed[0].productId);
          setFallbackProducts([]);
        } else {
          try {
            const prodRes = await apiFetch<ProductListResponse>(
              "/api/v1/products?page_size=50",
            );
            const list: ProductCandidateOption[] = (prodRes.items ?? []).map(
              (p: ProductItem) => ({
                productId: p.id ?? p.product_id ?? 0,
                partNumber: p.part_number,
                productName: p.product_name ?? p.name ?? p.part_number,
                similarityPercent: null,
                hsCode: p.hs_code ?? null,
                originCountry: p.origin_country ?? null,
                registeredSupplierCount:
                  p.registered_supplier_count ?? p.suppliers_count ?? null,
              }),
            );
            setFallbackProducts(list);
            setSelectedProductId(list[0]?.productId ?? null);
          } catch {
            setFallbackProducts([]);
          }
        }
      }
    } finally {
      setLoadingContext(false);
    }
  }, [run.case_id, run.pending_clarification, run.run_status]);

  useEffect(() => {
    setSelectedProductId(null);
    setSelectedSupplierCodes([]);
    setResponseNote("");
    setCardError(null);
    setCardNotice(null);
    void loadContext();
  }, [runId, loadContext]);

  if (run.run_status !== "PAUSED") {
    return null;
  }

  async function resumeAgentRun(
    userPrompt?: string,
    triggerSource?: AgentResumeTriggerSource,
  ) {
    setSubmitting(true);
    setCardError(null);
    try {
      const resolvedTriggerSource: AgentResumeTriggerSource =
        triggerSource ??
        (run.stop_reason === "WAITING_SUPPLIER_QUOTES"
          ? "SUPPLIER_QUOTE_UPLOAD"
          : "CLARIFICATION_RESUME");
      const body: ResumeAgentRunRequest = {
        trigger_source: resolvedTriggerSource,
      };
      if (userPrompt && userPrompt.trim()) {
        body.user_prompt = userPrompt.trim();
      }
      const nextRun = await apiFetch<AgentRunResponse>(
        `/api/v1/agent/runs/${runId}/resume`,
        {
          method: "POST",
          body,
        },
      );
      onCaseUpdated?.();
      onResumed(nextRun);
    } catch (err) {
      setCardError(formatResumeError(err, "Agent 재개에 실패했습니다."));
    } finally {
      setSubmitting(false);
    }
  }

  // Case B: WAITING_SUPPLIER_QUOTES
  if (run.stop_reason === "WAITING_SUPPLIER_QUOTES") {
    const srfqCount = caseDetail?.supplier_rfqs.length ?? null;
    const quoteCount = caseDetail?.supplier_quotes.length ?? null;

    return (
      <div className="rounded-xl border border-sky-300 bg-sky-50/80 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-2.5">
            <PauseCircle className="mt-0.5 h-5 w-5 shrink-0 text-sky-700" />
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="text-xs font-bold text-sky-950">
                  공급업체 회신 대기 중 (WAITING_SUPPLIER_QUOTES)
                </h4>
                {srfqCount !== null && quoteCount !== null && (
                  <span className="rounded-full border border-sky-200 bg-white px-2 py-0.5 font-mono text-[10px] font-semibold text-sky-800">
                    SRFQ {srfqCount}건 · 회신 {quoteCount}건
                  </span>
                )}
              </div>
              <p className="mt-1 text-xs leading-relaxed text-sky-900">
                부족 품목에 대한 공급업체 견적 요청서(SRFQ) 초안이 생성되어
                Agent가 일시정지되었습니다. 거래 건 상세의{" "}
                <strong>Supplier Quotes</strong> 탭에서 공급업체 회신 PDF를
                업로드·선정한 뒤 Agent를 재개하세요.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {run.case_id !== null && (
              <Link
                href={`/cases/${run.case_id}?tab=supplier-quotes`}
                className="inline-flex items-center gap-1.5 rounded-lg border border-sky-300 bg-white px-3 py-2 text-xs font-semibold text-sky-800 transition hover:bg-sky-100"
              >
                Supplier Quotes 탭으로 이동
                <ExternalLink className="h-3.5 w-3.5" />
              </Link>
            )}
            <button
              type="button"
              disabled={submitting}
              onClick={() =>
                void resumeAgentRun(
                  "현재 DB 상태(공급업체 회신 및 선정 결과)를 확인하고 후속 단계를 이어서 진행해 주세요.",
                  "SUPPLIER_QUOTE_UPLOAD",
                )
              }
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50"
            >
              {submitting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              현재 DB 상태로 Agent 재개
            </button>
          </div>
        </div>

        {cardError && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{cardError}</span>
          </div>
        )}
      </div>
    );
  }

  // Case A: NEEDS_CLARIFICATION
  if (run.stop_reason === "NEEDS_CLARIFICATION" && liveClarification) {
    const clarId = liveClarification.id;
    const clarType = liveClarification.clarification_type;
    const caseId = run.case_id ?? liveClarification.case_id ?? null;

    // Already resolved in DB?
    if (liveClarification.status !== "PENDING") {
      return (
        <div className="rounded-xl border border-emerald-300 bg-emerald-50/80 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-2.5">
              <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-700" />
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h4 className="text-xs font-bold text-emerald-950">
                    담당자 확인 요청이 이미 해결되었습니다 ({liveClarification.status})
                  </h4>
                  <span className="rounded bg-emerald-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-emerald-800">
                    {clarType}
                  </span>
                </div>
                <p className="mt-1 text-xs text-emerald-900">
                  {liveClarification.question_text}
                </p>
              </div>
            </div>
            <button
              type="button"
              disabled={submitting}
              onClick={() =>
                void resumeAgentRun(
                  "담당자 확인 응답이 완료되었습니다. 최신 DB 상태를 기준으로 이어서 진행해 주세요.",
                  "CLARIFICATION_RESUME",
                )
              }
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-700 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-emerald-800 disabled:opacity-50"
            >
              {submitting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              현재 DB 상태로 Agent 재개
            </button>
          </div>
          {cardError && (
            <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{cardError}</span>
            </div>
          )}
        </div>
      );
    }

    const productCandidates =
      clarType === "PRODUCT_MISMATCH"
        ? extractProductCandidates(liveClarification.options_json ?? []).length >
          0
          ? extractProductCandidates(liveClarification.options_json ?? [])
          : fallbackProducts
        : [];

    const catalogHints =
      clarType === "UNREGISTERED_PRICE_OR_SUPPLIER"
        ? extractCatalogHints(liveClarification.options_json ?? [])
        : [];

    const targetItem =
      liveClarification.target_case_item_id && caseDetail
        ? caseDetail.items.find(
            (i) => i.id === liveClarification.target_case_item_id,
          )
        : null;

    async function handleApproveNewCustomer() {
      if (!isManager || !customerDetail) return;
      setApprovingCustomer(true);
      setCardError(null);
      setCardNotice(null);
      try {
        const cid = customerDetail.id ?? customerDetail.customer_id ?? 0;
        const payload: ApproveCustomerRequest = {
          default_payment_terms:
            customerDetail.default_payment_terms ||
            "30% Advance, 70% Prior to Shipment",
          notes:
            customerDetail.notes ||
            "Agent Console에서 신규 거래처 결제 조건 확인 후 승인",
        };
        const approved = await apiFetch<Customer>(
          `/api/v1/customers/${cid}/approve`,
          {
            method: "POST",
            body: payload,
          },
        );
        setCustomerDetail({ ...customerDetail, ...approved });
        setCardNotice(
          `고객사 '${approved.company_name}'가 ACTIVE 상태로 승인되었습니다. 이제 '확인 완료 및 Agent 재개'를 클릭하세요.`,
        );
        onCaseUpdated?.();
      } catch (err) {
        setCardError(
          formatApiError(err, "신규 고객사 승인 처리에 실패했습니다."),
        );
      } finally {
        setApprovingCustomer(false);
      }
    }

    async function handleAnswerAndResume(
      answerBody: ClarificationAnswerRequest,
      resumePrompt: string,
    ) {
      if (!caseId) {
        setCardError("대상 거래 건(case_id)을 찾을 수 없습니다.");
        return;
      }
      setSubmitting(true);
      setCardError(null);
      setCardNotice(null);

      try {
        await apiFetch<ClarificationAnswerResponse>(
          `/api/v1/cases/${caseId}/clarifications/${clarId}/answer`,
          {
            method: "POST",
            body: { ...answerBody, auto_resume_agent: false },
          },
        );
      } catch (err) {
        setCardError(
          formatApiError(err, "담당자 확인 응답 저장에 실패했습니다."),
        );
        setSubmitting(false);
        return;
      }

      // Clarification resolved in DB; now resume the agent run.
      try {
        const nextRun = await apiFetch<AgentRunResponse>(
          `/api/v1/agent/runs/${runId}/resume`,
          {
            method: "POST",
            body: {
              user_prompt: resumePrompt,
              trigger_source: "CLARIFICATION_RESUME",
            } satisfies ResumeAgentRunRequest,
          },
        );
        onCaseUpdated?.();
        onResumed(nextRun);
      } catch (err) {
        // Refresh context so card shows clarification is already RESOLVED and user can retry resume.
        await loadContext();
        onCaseUpdated?.();
        setCardError(
          `담당자 응답은 저장되었으나 Agent 재개 중 오류가 발생했습니다 — ${formatResumeError(err, "Agent 재개 실패")}`,
        );
      } finally {
        setSubmitting(false);
      }
    }

    function toggleSupplierCode(code: string) {
      setSelectedSupplierCodes((prev) =>
        prev.includes(code)
          ? prev.filter((c) => c !== code)
          : [...prev, code],
      );
    }

    const isDraftNewCustomer =
      clarType === "NEW_CUSTOMER" &&
      customerDetail !== null &&
      customerDetail.status !== "ACTIVE";

    return (
      <div className="rounded-xl border-2 border-amber-300 bg-amber-50/70 p-4 shadow-xs">
        {/* Header */}
        <div className="flex flex-wrap items-start justify-between gap-2 border-b border-amber-200/80 pb-3">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" />
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded-full border border-amber-300 bg-amber-100 px-2.5 py-0.5 text-[11px] font-bold text-amber-950">
                  Human Pause · 담당자 확인 필요
                </span>
                <span className="rounded bg-white/90 px-2 py-0.5 font-mono text-[10px] font-semibold text-amber-900">
                  {CLARIFICATION_TYPE_LABELS[clarType] ?? clarType}
                </span>
              </div>
              <p className="mt-2 text-xs font-semibold leading-relaxed text-amber-950">
                {liveClarification.question_text}
              </p>
              {targetItem && (
                <p className="mt-1 text-[11px] text-amber-800">
                  대상 품목 (Line #{targetItem.line_no}):{" "}
                  <span className="font-mono font-semibold">
                    {targetItem.raw_part_number || "-"}
                  </span>{" "}
                  · {targetItem.raw_description || "-"} ({targetItem.quantity}{" "}
                  {targetItem.unit})
                </p>
              )}
            </div>
          </div>

          <button
            type="button"
            onClick={() => void loadContext()}
            disabled={loadingContext}
            className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-white px-2.5 py-1.5 text-[11px] font-medium text-amber-900 transition hover:bg-amber-100 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3 w-3 ${loadingContext ? "animate-spin" : ""}`}
            />
            상태 새로고침
          </button>
        </div>

        {/* Body by clarification_type */}
        <div className="mt-3.5 space-y-3">
          {/* 1. PRODUCT_MISMATCH */}
          {clarType === "PRODUCT_MISMATCH" && (
            <div className="space-y-3">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                <Package className="h-3.5 w-3.5 text-amber-700" />
                유사 품목 후보 선택 (pg_trgm 유사도 기준)
              </div>

              {productCandidates.length === 0 ? (
                <div className="rounded-lg border border-amber-200 bg-white p-3 text-xs text-slate-600">
                  표시할 유사 품목 후보가 없습니다. 품목 마스터를 확인한 뒤
                  응답을 입력해 주세요.
                </div>
              ) : (
                <div className="space-y-2">
                  {productCandidates.map((cand) => {
                    const checked = selectedProductId === cand.productId;
                    return (
                      <label
                        key={cand.productId}
                        className={`flex cursor-pointer items-center justify-between gap-3 rounded-lg border p-3 transition ${
                          checked
                            ? "border-sky-500 bg-sky-50/70 ring-1 ring-sky-500/30"
                            : "border-slate-200 bg-white hover:border-slate-300"
                        }`}
                      >
                        <div className="flex items-start gap-2.5">
                          <input
                            type="radio"
                            name={`product-candidate-${clarId}`}
                            checked={checked}
                            onChange={() =>
                              setSelectedProductId(cand.productId)
                            }
                            className="mt-0.5 h-4 w-4 border-slate-300 text-sky-600 focus:ring-sky-500"
                          />
                          <div>
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-xs font-bold text-slate-900">
                                {cand.partNumber}
                              </span>
                              <span className="text-xs font-medium text-slate-700">
                                {cand.productName}
                              </span>
                            </div>
                            <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                              {cand.hsCode && <span>HS: {cand.hsCode}</span>}
                              {cand.originCountry && (
                                <span>원산지: {cand.originCountry}</span>
                              )}
                              {cand.registeredSupplierCount !== null && (
                                <span>
                                  등록 공급업체: {cand.registeredSupplierCount}곳
                                </span>
                              )}
                            </div>
                          </div>
                        </div>

                        {cand.similarityPercent && (
                          <span className="shrink-0 rounded-full border border-sky-200 bg-sky-50 px-2.5 py-0.5 font-mono text-[11px] font-bold text-sky-800">
                            유사도 {cand.similarityPercent}
                          </span>
                        )}
                      </label>
                    );
                  })}
                </div>
              )}

              <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  disabled={submitting || selectedProductId === null}
                  onClick={() => {
                    const chosen = productCandidates.find(
                      (c) => c.productId === selectedProductId,
                    );
                    if (!chosen) return;
                    void handleAnswerAndResume(
                      {
                        resolution_type: "SELECT_PRODUCT_MATCH",
                        answer_payload: {
                          selected_product_id: chosen.productId,
                          selected_part_number: chosen.partNumber,
                          case_item_id:
                            liveClarification.target_case_item_id ?? undefined,
                        },
                        comment: `담당자가 유사 품목 ${chosen.partNumber} (${chosen.productName})을 선택했습니다.`,
                      },
                      `불일치 품목에 대해 ${chosen.partNumber} (${chosen.productName})로 확정했습니다. 재고 확인 및 후속 절차를 이어서 진행해 주세요.`,
                    );
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {submitting ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5" />
                  )}
                  선택 후 Agent 재개
                </button>
              </div>
            </div>
          )}

          {/* 2. UNREGISTERED_PRICE_OR_SUPPLIER */}
          {clarType === "UNREGISTERED_PRICE_OR_SUPPLIER" && (
            <div className="space-y-3">
              {catalogHints.length > 0 && (
                <div className="rounded-lg border border-sky-200 bg-white p-3">
                  <div className="flex items-center gap-1.5 text-[11px] font-bold text-sky-900">
                    <Info className="h-3.5 w-3.5 text-sky-600" />
                    카탈로그 / 제조사 검색 힌트
                  </div>
                  <ul className="mt-1.5 space-y-1 text-xs text-slate-700">
                    {catalogHints.map((hint, idx) => (
                      <li key={idx}>• {hint}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div>
                <div className="mb-2 flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                    <Factory className="h-3.5 w-3.5 text-amber-700" />
                    견적 요청 대상 ERP 공급업체 선택 (복수 선택 가능)
                  </span>
                  <span className="font-mono text-[11px] text-slate-500">
                    선택됨: {selectedSupplierCodes.length}곳
                  </span>
                </div>

                {loadingContext && supplierOptions.length === 0 ? (
                  <div className="flex items-center gap-2 rounded-lg border border-slate-200 bg-white p-3 text-xs text-slate-500">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ERP 공급업체 목록을 불러오는 중...
                  </div>
                ) : supplierOptions.length === 0 ? (
                  <div className="rounded-lg border border-amber-200 bg-white p-3 text-xs text-slate-600">
                    ERP 공급업체 목록을 불러오지 못했습니다. 아래 메모에
                    공급업체 코드를 입력하거나 ERP 연결을 확인해 주세요.
                  </div>
                ) : (
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {supplierOptions.map((sup) => {
                      const checked = selectedSupplierCodes.includes(sup.code);
                      return (
                        <label
                          key={sup.code}
                          className={`flex cursor-pointer items-start gap-2.5 rounded-lg border p-3 transition ${
                            checked
                              ? "border-sky-500 bg-sky-50/70 ring-1 ring-sky-500/30"
                              : "border-slate-200 bg-white hover:border-slate-300"
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleSupplierCode(sup.code)}
                            className="mt-0.5 h-4 w-4 rounded border-slate-300 text-sky-600 focus:ring-sky-500"
                          />
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span className="font-mono text-[11px] font-bold text-slate-900">
                                {sup.code}
                              </span>
                              <span className="truncate text-xs font-semibold text-slate-800">
                                {sup.name}
                              </span>
                            </div>
                            <div className="mt-0.5 text-[11px] text-slate-500">
                              {[
                                sup.country,
                                sup.leadTimeDays !== null
                                  ? `기본 납기 ${sup.leadTimeDays}일`
                                  : null,
                              ]
                                .filter(Boolean)
                                .join(" · ") || "Mock ERP 등록 공급업체"}
                            </div>
                          </div>
                        </label>
                      );
                    })}
                  </div>
                )}
              </div>

              <div>
                <input
                  type="text"
                  value={responseNote}
                  onChange={(e) => setResponseNote(e.target.value)}
                  placeholder="추가 지시 메모 (선택 사항)"
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <div className="flex flex-wrap items-center justify-end gap-2">
                <button
                  type="button"
                  disabled={submitting || selectedSupplierCodes.length === 0}
                  onClick={() =>
                    void handleAnswerAndResume(
                      {
                        resolution_type: "ASSIGN_SUPPLIERS",
                        answer_payload: {
                          supplier_codes: selectedSupplierCodes,
                          case_item_id:
                            liveClarification.target_case_item_id ?? undefined,
                        },
                        comment:
                          responseNote.trim() ||
                          `지정 공급업체: ${selectedSupplierCodes.join(", ")}`,
                      },
                      `담당자가 공급업체(${selectedSupplierCodes.join(", ")})를 지정했습니다. 해당 공급업체로 견적 요청서(SRFQ)를 생성하고 후속 단계를 진행해 주세요.`,
                    )
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {submitting ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5" />
                  )}
                  공급업체 지정 후 Agent 재개
                </button>
              </div>
            </div>
          )}

          {/* 3. NEW_CUSTOMER */}
          {clarType === "NEW_CUSTOMER" && (
            <div className="space-y-3">
              <div className="rounded-lg border border-amber-200 bg-white p-3.5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Building2 className="h-4 w-4 text-amber-700" />
                      <span className="text-xs font-bold text-slate-900">
                        {customerDetail?.company_name ||
                          caseDetail?.customer_name ||
                          "신규 거래처 (DRAFT)"}
                      </span>
                      {customerDetail && (
                        <span
                          className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-bold ${
                            customerDetail.status === "ACTIVE"
                              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                              : "border-amber-200 bg-amber-50 text-amber-900"
                          }`}
                        >
                          {customerDetail.status === "ACTIVE"
                            ? "ACTIVE (승인 완료)"
                            : `${customerDetail.status} (승인 대기)`}
                        </span>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-600">
                      {(customerDetail?.country ||
                        caseDetail?.customer_country) && (
                        <span>
                          국가:{" "}
                          {customerDetail?.country ||
                            caseDetail?.customer_country}
                        </span>
                      )}
                      {customerDetail?.contact_email && (
                        <span>이메일: {customerDetail.contact_email}</span>
                      )}
                    </div>
                    <div className="mt-2 rounded-md border border-sky-100 bg-sky-50/70 px-2.5 py-1.5 text-[11px] text-sky-900">
                      <strong>사내 규정 기본 결제 조건:</strong>{" "}
                      <span className="font-mono font-semibold">
                        {customerDetail?.default_payment_terms ||
                          caseDetail?.customer_payment_terms ||
                          "30% Advance, 70% Prior to Shipment"}
                      </span>
                      <span className="ml-1 text-sky-700">
                        (신규 해외 거래처 선금 30% / 선적 전 잔금 70% 정책)
                      </span>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {customerDetail && customerDetail.status === "DRAFT" ? (
                      <button
                        type="button"
                        disabled={!isManager || approvingCustomer}
                        onClick={() => void handleApproveNewCustomer()}
                        title={
                          isManager
                            ? "신규 DRAFT 고객사를 ACTIVE 상태로 승인합니다"
                            : "MANAGER 권한이 필요합니다"
                        }
                        className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold transition ${
                          isManager
                            ? "bg-emerald-600 text-white hover:bg-emerald-700 disabled:opacity-50"
                            : "cursor-not-allowed border border-slate-200 bg-slate-100 text-slate-400"
                        }`}
                      >
                        {approvingCustomer ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : isManager ? (
                          <ShieldCheck className="h-3.5 w-3.5" />
                        ) : (
                          <Lock className="h-3.5 w-3.5" />
                        )}
                        고객사 승인 (MANAGER)
                      </button>
                    ) : customerDetail?.status === "ACTIVE" ? (
                      <span className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800">
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        승인 완료 (ACTIVE)
                      </span>
                    ) : null}

                    <Link
                      href="/master-data"
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
                    >
                      고객사 마스터 (/master-data)
                      <ArrowRight className="h-3.5 w-3.5" />
                    </Link>
                  </div>
                </div>

                {!isManager && isDraftNewCustomer && (
                  <p className="mt-2.5 flex items-center gap-1.5 text-[11px] font-medium text-amber-800">
                    <Lock className="h-3.5 w-3.5 shrink-0" />
                    신규 DRAFT 고객사 승인은 MANAGER 권한이 필요합니다. MANAGER
                    계정으로 승인한 뒤 &apos;상태 새로고침&apos;을 눌러 Agent를
                    재개할 수 있습니다.
                  </p>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <input
                  type="text"
                  value={responseNote}
                  onChange={(e) => setResponseNote(e.target.value)}
                  placeholder="확인 메모 (예: 신규 거래처 승인 및 선금 30% 결제 조건 확인)"
                  className="min-w-[220px] flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none"
                />
                <button
                  type="button"
                  disabled={submitting || isDraftNewCustomer}
                  title={
                    isDraftNewCustomer
                      ? "먼저 MANAGER가 고객사를 ACTIVE 상태로 승인해야 합니다"
                      : "신규 거래처 확인 완료 후 Agent를 재개합니다"
                  }
                  onClick={() =>
                    void handleAnswerAndResume(
                      {
                        resolution_type: "CUSTOMER_APPROVED",
                        answer_payload: {
                          customer_id:
                            customerDetail?.id ??
                            caseDetail?.customer_id ??
                            undefined,
                          confirmed: true,
                        },
                        comment:
                          responseNote.trim() ||
                          "신규 거래처 승인 및 결제 조건 확인 완료",
                      },
                      "신규 거래처 승인이 완료(ACTIVE)되었습니다. 재고 확인 및 견적 처리를 이어서 진행해 주세요.",
                    )
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {submitting ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5" />
                  )}
                  확인 완료 및 Agent 재개
                </button>
              </div>
            </div>
          )}

          {/* 4. ORIGIN_MISMATCH / INCOTERMS_SURCHARGE / OCR_UNCERTAIN / OTHER */}
          {clarType !== "PRODUCT_MISMATCH" &&
            clarType !== "UNREGISTERED_PRICE_OR_SUPPLIER" &&
            clarType !== "NEW_CUSTOMER" && (
              <div className="space-y-3">
                {clarType === "INCOTERMS_SURCHARGE" && caseId !== null && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-white px-3 py-2.5 text-xs text-amber-900">
                    <span>
                      비-FOB(CIF 등) 조건은 거래 건 상세 화면에서 부대비용
                      금액을 입력하고 확정(`surcharge_confirmed`)해야 견적서
                      초안을 생성할 수 있습니다.
                    </span>
                    <Link
                      href={`/cases/${caseId}`}
                      className="inline-flex items-center gap-1 rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1 text-[11px] font-semibold text-amber-950 hover:bg-amber-100"
                    >
                      거래 건 상세에서 부대비용 확정
                      <ExternalLink className="h-3 w-3" />
                    </Link>
                  </div>
                )}

                <div>
                  <label className="block text-xs font-semibold text-slate-800">
                    담당자 확인 응답 / 메모
                  </label>
                  <textarea
                    rows={2}
                    value={responseNote}
                    onChange={(e) => setResponseNote(e.target.value)}
                    placeholder="확인 결과나 처리 지침을 입력해 주세요. (예: 원산지 변경 확인 완료, 부대비용 확정 완료)"
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none"
                  />
                </div>

                <div className="flex justify-end">
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() =>
                      void handleAnswerAndResume(
                        {
                          resolution_type: clarType,
                          confirm: true,
                          note: responseNote.trim() || "담당자 확인 완료",
                          answer_payload: {
                            confirm: true,
                            note: responseNote.trim() || "담당자 확인 완료",
                          },
                          comment: responseNote.trim() || "담당자 확인 완료",
                        },
                        responseNote.trim()
                          ? `담당자 확인 응답: ${responseNote.trim()}. 이어서 진행해 주세요.`
                          : "담당자 확인을 완료했습니다. 최신 DB 상태를 기준으로 후속 처리를 이어서 진행해 주세요.",
                      )
                    }
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50"
                  >
                    {submitting ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Play className="h-3.5 w-3.5" />
                    )}
                    응답 후 Agent 재개
                  </button>
                </div>
              </div>
            )}
        </div>

        {cardNotice && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
            <span>{cardNotice}</span>
          </div>
        )}
        {cardError && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
            <span>{cardError}</span>
          </div>
        )}
      </div>
    );
  }

  // Fallback for any PAUSED run without pending_clarification details
  return (
    <div className="rounded-xl border border-amber-300 bg-amber-50/70 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-start gap-2.5">
          <PauseCircle className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" />
          <div>
            <h4 className="text-xs font-bold text-amber-950">
              Agent 실행 일시정지 ({run.stop_reason || "PAUSED"})
            </h4>
            <p className="mt-0.5 text-xs text-amber-900">
              담당자 조치 후 아래 버튼으로 최신 DB 상태에서 Agent를 재개할 수
              있습니다.
            </p>
          </div>
        </div>
        <button
          type="button"
          disabled={submitting}
          onClick={() => void resumeAgentRun()}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50"
        >
          {submitting ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Play className="h-3.5 w-3.5" />
          )}
          현재 DB 상태로 Agent 재개
        </button>
      </div>
      {cardError && (
        <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{cardError}</span>
        </div>
      )}
    </div>
  );
}
