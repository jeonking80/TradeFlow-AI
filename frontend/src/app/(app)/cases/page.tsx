"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  Briefcase,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  Upload,
  X,
} from "lucide-react";

import { StatusBadge } from "@/components/common/StatusBadge";
import {
  QUOTATION_STATUS_META,
  formatApiError,
  formatDateTime,
  formatUsd,
} from "@/components/cases/helpers";
import { apiFetch } from "@/lib/api";
import {
  CASE_STATUS_META,
  CASE_STATUS_ORDER,
  type CaseDetailResponse,
  type CaseListItem,
  type CaseListResponse,
  type CaseStatus,
  type CreateCaseItemInput,
  type CreateCaseRequest,
  type Customer,
  type CustomerListResponse,
} from "@/lib/types";

const PAGE_SIZE = 20;

interface DraftLineItem {
  key: number;
  raw_part_number: string;
  raw_description: string;
  quantity: string;
  unit: string;
}

export default function CasesListPage() {
  const router = useRouter();

  const [activeStatus, setActiveStatus] = useState<CaseStatus | "ALL">("ALL");
  const [searchInput, setSearchInput] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [page, setPage] = useState(1);

  const [cases, setCases] = useState<CaseListItem[]>([]);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Manual case creation modal state
  const [createOpen, setCreateOpen] = useState(false);
  const [activeCustomers, setActiveCustomers] = useState<Customer[]>([]);
  const [loadingCustomers, setLoadingCustomers] = useState(false);
  const [customerId, setCustomerId] = useState("");
  const [incoterms, setIncoterms] = useState("FOB Busan");
  const [portOfLoading, setPortOfLoading] = useState("Busan, Republic of Korea");
  const [portOfDischarge, setPortOfDischarge] = useState("");
  const [deliveryDays, setDeliveryDays] = useState("42");
  const [deliveryText, setDeliveryText] = useState("");
  const [draftItems, setDraftItems] = useState<DraftLineItem[]>([
    {
      key: 1,
      raw_part_number: "",
      raw_description: "",
      quantity: "1",
      unit: "EA",
    },
  ]);
  const [submittingCreate, setSubmittingCreate] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  // Read initial ?status= query param safely on client mount
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const initialStatus = params.get("status") as CaseStatus | null;
    if (initialStatus && CASE_STATUS_ORDER.includes(initialStatus)) {
      setActiveStatus(initialStatus);
    }
    const initialQ = params.get("q");
    if (initialQ) {
      setSearchInput(initialQ);
      setAppliedQuery(initialQ);
    }
  }, []);

  const fetchCases = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams();
      qs.set("page", String(page));
      qs.set("page_size", String(PAGE_SIZE));
      if (activeStatus !== "ALL") {
        qs.set("status", activeStatus);
      }
      if (appliedQuery.trim()) {
        qs.set("q", appliedQuery.trim());
      }
      const res = await apiFetch<CaseListResponse>(
        `/api/v1/cases?${qs.toString()}`,
      );
      setCases(res.items ?? []);
      setTotal(res.total ?? 0);
      setTotalPages(Math.max(1, res.total_pages ?? 1));
    } catch (err) {
      setError(formatApiError(err, "거래 건 목록을 불러오지 못했습니다."));
    } finally {
      setLoading(false);
    }
  }, [page, activeStatus, appliedQuery]);

  useEffect(() => {
    void fetchCases();
  }, [fetchCases]);

  async function openCreateModal() {
    setCreateOpen(true);
    setCreateError(null);
    setLoadingCustomers(true);
    try {
      const res = await apiFetch<CustomerListResponse>(
        "/api/v1/customers?status=ACTIVE&page_size=100",
      );
      setActiveCustomers(res.items ?? []);
    } catch {
      setActiveCustomers([]);
    } finally {
      setLoadingCustomers(false);
    }
  }

  function handleAddLineItem() {
    setDraftItems((prev) => [
      ...prev,
      {
        key: Date.now() + prev.length,
        raw_part_number: "",
        raw_description: "",
        quantity: "1",
        unit: "EA",
      },
    ]);
  }

  function handleRemoveLineItem(key: number) {
    setDraftItems((prev) =>
      prev.length <= 1 ? prev : prev.filter((item) => item.key !== key),
    );
  }

  function handleUpdateLineItem(
    key: number,
    field: keyof Omit<DraftLineItem, "key">,
    value: string,
  ) {
    setDraftItems((prev) =>
      prev.map((item) =>
        item.key === key ? { ...item, [field]: value } : item,
      ),
    );
  }

  async function handleCreateCase(e: FormEvent) {
    e.preventDefault();
    setSubmittingCreate(true);
    setCreateError(null);

    try {
      const validItems: CreateCaseItemInput[] = draftItems
        .filter((it) => it.raw_description.trim() || it.raw_part_number.trim())
        .map((it, idx) => ({
          line_no: idx + 1,
          raw_part_number: it.raw_part_number.trim() || null,
          raw_description:
            it.raw_description.trim() || it.raw_part_number.trim(),
          quantity: Math.max(1, Number(it.quantity) || 1),
          unit: it.unit.trim() || "EA",
        }));

      if (validItems.length === 0) {
        setCreateError("최소 1개 이상의 요청 품목(품목번호 또는 품목명)을 입력해 주세요.");
        setSubmittingCreate(false);
        return;
      }

      const payload: CreateCaseRequest = {
        customer_id: customerId ? Number(customerId) : null,
        incoterms: incoterms.trim() || "FOB Busan",
        port_of_loading: portOfLoading.trim() || "Busan, Republic of Korea",
        port_of_discharge: portOfDischarge.trim() || null,
        requested_delivery_days:
          deliveryDays.trim() !== "" ? Number(deliveryDays) : null,
        requested_delivery_text: deliveryText.trim() || null,
        items: validItems,
      };

      const created = await apiFetch<CaseDetailResponse>("/api/v1/cases", {
        method: "POST",
        body: payload,
      });

      setCreateOpen(false);
      router.push(`/cases/${created.id}`);
    } catch (err) {
      setCreateError(formatApiError(err, "신규 거래 건 생성에 실패했습니다."));
    } finally {
      setSubmittingCreate(false);
    }
  }

  function handleSearchSubmit(e: FormEvent) {
    e.preventDefault();
    setPage(1);
    setAppliedQuery(searchInput);
  }

  function handleStatusSelect(status: CaseStatus | "ALL") {
    setActiveStatus(status);
    setPage(1);
  }

  return (
    <div className="space-y-5">
      {/* Header Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <form
          onSubmit={handleSearchSubmit}
          className="flex w-full max-w-md items-center gap-2"
        >
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <input
              type="text"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Case No, 고객사명 검색..."
              className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20"
            />
          </div>
          <button
            type="submit"
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
          >
            검색
          </button>
          {appliedQuery && (
            <button
              type="button"
              onClick={() => {
                setSearchInput("");
                setAppliedQuery("");
                setPage(1);
              }}
              className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs font-medium text-slate-600 hover:bg-slate-100"
            >
              초기화
            </button>
          )}
        </form>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void fetchCases()}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
            />
            새로고침
          </button>
          <button
            type="button"
            onClick={openCreateModal}
            className="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3.5 py-2 text-xs font-semibold text-sky-700 transition hover:bg-sky-100"
          >
            <Plus className="h-3.5 w-3.5" />
            신규 거래 건 수동 생성
          </button>
          <Link
            href="/documents"
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800"
          >
            <Upload className="h-3.5 w-3.5" />+ RFQ 문서 업로드
          </Link>
        </div>
      </div>

      {/* 8-Status Filter Chips */}
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
        <button
          type="button"
          onClick={() => handleStatusSelect("ALL")}
          className={`rounded-full border px-3 py-1 text-xs font-semibold transition ${
            activeStatus === "ALL"
              ? "border-[#0f172a] bg-[#0f172a] text-white"
              : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
          }`}
        >
          전체 (ALL)
        </button>
        {CASE_STATUS_ORDER.map((status) => {
          const meta = CASE_STATUS_META[status];
          const selected = activeStatus === status;
          return (
            <button
              key={status}
              type="button"
              onClick={() => handleStatusSelect(status)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition ${
                selected
                  ? "border-sky-600 bg-sky-50 text-sky-800 ring-1 ring-sky-600/20"
                  : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
              }`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
              <span>{meta.labelKo}</span>
              <span className="font-mono text-[10px] opacity-70">{status}</span>
            </button>
          );
        })}
      </div>

      {error && (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void fetchCases()}
            className="rounded-md border border-rose-300 bg-white px-2.5 py-1 font-semibold text-rose-700 hover:bg-rose-50"
          >
            재시도
          </button>
        </div>
      )}

      {/* Cases Table */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50/60 px-4 py-2.5 text-xs text-slate-500">
          <span>
            총 <strong className="text-slate-900">{total}</strong>건의 거래 건
          </span>
          <span>
            페이지 {page} / {totalPages}
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead className="bg-slate-50 font-semibold text-slate-600">
              <tr>
                <th className="px-4 py-3">Case No</th>
                <th className="px-4 py-3">고객사</th>
                <th className="px-4 py-3">품목 수</th>
                <th className="px-4 py-3">인코텀즈 / 부대비용</th>
                <th className="px-4 py-3">현재 상태</th>
                <th className="px-4 py-3">최신 견적서</th>
                <th className="px-4 py-3 text-right">견적 합계 (USD)</th>
                <th className="px-4 py-3">최종 업데이트</th>
                <th className="px-4 py-3 text-right">상세</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {loading ? (
                <tr>
                  <td colSpan={9} className="px-6 py-12 text-center">
                    <div className="inline-flex items-center gap-2 text-xs text-slate-500">
                      <Loader2 className="h-4 w-4 animate-spin text-sky-600" />
                      거래 건 목록을 불러오는 중...
                    </div>
                  </td>
                </tr>
              ) : cases.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-6 py-12 text-center">
                    <div className="mx-auto flex max-w-md flex-col items-center">
                      <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-slate-100 text-slate-400">
                        <Briefcase className="h-5 w-5" />
                      </div>
                      <p className="mt-3 text-sm font-semibold text-slate-800">
                        조건에 해당하는 거래 건이 없습니다
                        {activeStatus !== "ALL" && (
                          <span className="ml-2">
                            <StatusBadge status={activeStatus} />
                          </span>
                        )}
                      </p>
                      <p className="mt-1 text-xs text-slate-500">
                        RFQ 문서를 업로드하거나 상단의 &apos;신규 거래 건 수동
                        생성&apos; 버튼으로 새 거래 건을 등록할 수 있습니다.
                      </p>
                      <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                        <button
                          type="button"
                          onClick={openCreateModal}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3.5 py-2 text-xs font-semibold text-sky-700 hover:bg-sky-100"
                        >
                          <Plus className="h-3.5 w-3.5" />
                          신규 거래 건 수동 생성
                        </button>
                        <Link
                          href="/documents"
                          className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800"
                        >
                          <Upload className="h-3.5 w-3.5" />
                          RFQ 문서 업로드
                        </Link>
                      </div>
                    </div>
                  </td>
                </tr>
              ) : (
                cases.map((item) => {
                  const quoStatusMeta = item.latest_quotation_status
                    ? QUOTATION_STATUS_META[item.latest_quotation_status]
                    : null;
                  return (
                    <tr
                      key={item.id}
                      onClick={() => router.push(`/cases/${item.id}`)}
                      className="cursor-pointer transition hover:bg-sky-50/40"
                    >
                      <td className="px-4 py-3 font-mono font-bold text-slate-900">
                        {item.case_no}
                      </td>
                      <td className="px-4 py-3">
                        <div className="font-semibold text-slate-800">
                          {item.customer_name || (
                            <span className="font-normal text-slate-400">
                              미지정
                            </span>
                          )}
                        </div>
                        {item.port_of_discharge && (
                          <div className="text-[11px] text-slate-400">
                            POD: {item.port_of_discharge}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3 font-mono text-slate-700">
                        {item.item_count}개 품목
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-medium text-slate-800">
                            {item.incoterms}
                          </span>
                          {item.requires_manual_surcharge && (
                            <span
                              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                                item.surcharge_confirmed
                                  ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                                  : "border-amber-300 bg-amber-50 text-amber-800"
                              }`}
                            >
                              {!item.surcharge_confirmed && (
                                <AlertTriangle className="h-2.5 w-2.5" />
                              )}
                              CIF 부대비용{" "}
                              {item.surcharge_confirmed
                                ? formatUsd(item.surcharge_amount)
                                : "미확정"}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <StatusBadge status={item.status} />
                      </td>
                      <td className="px-4 py-3">
                        {item.latest_quotation_no ? (
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono font-semibold text-slate-800">
                              {item.latest_quotation_no}
                            </span>
                            {quoStatusMeta && (
                              <span
                                className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${quoStatusMeta.className}`}
                              >
                                {quoStatusMeta.label}
                              </span>
                            )}
                          </div>
                        ) : (
                          <span className="text-slate-400">-</span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-right font-mono font-bold text-slate-900">
                        {formatUsd(item.latest_grand_total)}
                      </td>
                      <td className="px-4 py-3 text-slate-500">
                        {formatDateTime(item.updated_at)}
                      </td>
                      <td
                        className="px-4 py-3 text-right"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <Link
                          href={`/cases/${item.id}`}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:border-sky-300 hover:bg-sky-50 hover:text-sky-700"
                        >
                          워크스페이스
                          <ArrowRight className="h-3 w-3" />
                        </Link>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination Footer */}
        {totalPages > 1 && (
          <div className="flex items-center justify-between border-t border-slate-100 bg-slate-50/50 px-4 py-3 text-xs">
            <span className="text-slate-500">
              총 {total}건 중 {(page - 1) * PAGE_SIZE + 1}–
              {Math.min(page * PAGE_SIZE, total)}건 표시
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={page <= 1 || loading}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                이전
              </button>
              <span className="px-2 font-mono font-semibold text-slate-700">
                {page} / {totalPages}
              </span>
              <button
                type="button"
                disabled={page >= totalPages || loading}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
              >
                다음
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Manual Case Creation Modal */}
      {createOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  신규 거래 건 수동 생성
                </h3>
                <p className="mt-0.5 text-xs text-slate-500">
                  ACTIVE 고객사 및 품목 정보를 입력해 거래 건을 바로 생성합니다.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <form onSubmit={handleCreateCase} className="space-y-4 p-5">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    해외 고객사 (ACTIVE 고객사)
                  </label>
                  <select
                    value={customerId}
                    onChange={(e) => {
                      const val = e.target.value;
                      setCustomerId(val);
                      const picked = activeCustomers.find(
                        (c) => String(c.id ?? c.customer_id) === val,
                      );
                      if (picked?.default_incoterms) {
                        setIncoterms(picked.default_incoterms);
                      }
                    }}
                    disabled={loadingCustomers}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  >
                    <option value="">
                      {loadingCustomers
                        ? "고객사 목록 로딩 중..."
                        : "고객사 선택 (선택 사항)"}
                    </option>
                    {activeCustomers.map((c) => {
                      const cid = c.id ?? c.customer_id ?? 0;
                      return (
                        <option key={cid} value={String(cid)}>
                          {c.company_name}
                          {c.country ? ` (${c.country})` : ""}
                        </option>
                      );
                    })}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Incoterms
                  </label>
                  <input
                    type="text"
                    value={incoterms}
                    onChange={(e) => setIncoterms(e.target.value)}
                    placeholder="FOB Busan / CIF Singapore"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    선적항 (Port of Loading)
                  </label>
                  <input
                    type="text"
                    value={portOfLoading}
                    onChange={(e) => setPortOfLoading(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    도착항 (Port of Discharge)
                  </label>
                  <input
                    type="text"
                    value={portOfDischarge}
                    onChange={(e) => setPortOfDischarge(e.target.value)}
                    placeholder="Singapore"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    요청 납기 (일)
                  </label>
                  <input
                    type="number"
                    min={1}
                    value={deliveryDays}
                    onChange={(e) => setDeliveryDays(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="block text-xs font-semibold text-slate-700">
                    요청 납기 설명 (선택)
                  </label>
                  <input
                    type="text"
                    value={deliveryText}
                    onChange={(e) => setDeliveryText(e.target.value)}
                    placeholder="within 6 weeks after order"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                  />
                </div>
              </div>

              {/* Line Items Editor */}
              <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-slate-800">
                    요청 품목 (Items)
                  </span>
                  <button
                    type="button"
                    onClick={handleAddLineItem}
                    className="inline-flex items-center gap-1 rounded-md border border-sky-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-sky-700 hover:bg-sky-50"
                  >
                    <Plus className="h-3 w-3" />
                    품목 추가
                  </button>
                </div>

                <div className="space-y-2">
                  {draftItems.map((it, idx) => (
                    <div
                      key={it.key}
                      className="grid grid-cols-12 items-center gap-2 rounded-lg border border-slate-200 bg-white p-2"
                    >
                      <div className="col-span-3">
                        <input
                          type="text"
                          value={it.raw_part_number}
                          onChange={(e) =>
                            handleUpdateLineItem(
                              it.key,
                              "raw_part_number",
                              e.target.value,
                            )
                          }
                          placeholder={`Part No (#${idx + 1})`}
                          className="w-full rounded border border-slate-300 px-2 py-1.5 font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                        />
                      </div>
                      <div className="col-span-5">
                        <input
                          type="text"
                          value={it.raw_description}
                          onChange={(e) =>
                            handleUpdateLineItem(
                              it.key,
                              "raw_description",
                              e.target.value,
                            )
                          }
                          placeholder="품목명 (예: Hydraulic Pump HP-200)"
                          className="w-full rounded border border-slate-300 px-2 py-1.5 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                        />
                      </div>
                      <div className="col-span-2">
                        <input
                          type="number"
                          min={1}
                          value={it.quantity}
                          onChange={(e) =>
                            handleUpdateLineItem(
                              it.key,
                              "quantity",
                              e.target.value,
                            )
                          }
                          placeholder="수량"
                          className="w-full rounded border border-slate-300 px-2 py-1.5 font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                        />
                      </div>
                      <div className="col-span-1">
                        <input
                          type="text"
                          value={it.unit}
                          onChange={(e) =>
                            handleUpdateLineItem(it.key, "unit", e.target.value)
                          }
                          placeholder="EA"
                          className="w-full rounded border border-slate-300 px-1.5 py-1.5 text-center font-mono text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
                        />
                      </div>
                      <div className="col-span-1 text-right">
                        <button
                          type="button"
                          onClick={() => handleRemoveLineItem(it.key)}
                          disabled={draftItems.length <= 1}
                          className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600 disabled:opacity-30"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {createError && (
                <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                  {createError}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setCreateOpen(false)}
                  className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  취소
                </button>
                <button
                  type="submit"
                  disabled={submittingCreate}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  {submittingCreate && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  거래 건 생성
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
