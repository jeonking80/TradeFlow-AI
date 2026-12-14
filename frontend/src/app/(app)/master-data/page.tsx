"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Building2,
  CheckCircle2,
  Database,
  Edit3,
  Factory,
  Info,
  Loader2,
  Lock,
  Package,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  X,
} from "lucide-react";

import { ApiError, apiFetch } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type {
  ApproveCustomerRequest,
  CreateCustomerRequest,
  Customer,
  CustomerListResponse,
  CustomerStatus,
  ErpPurchasePriceItem,
  ErpPurchasePriceListResponse,
  ErpSupplierItem,
  ErpSupplierListResponse,
  ErpSyncMasterResponse,
  ProductDetail,
  ProductItem,
  ProductListResponse,
  RegisteredSupplier,
  UpdateCustomerRequest,
  UpdateProductTradeMetaRequest,
} from "@/lib/types";

type MasterTab = "customers" | "products" | "suppliers";
type CustomerStatusFilter = "ALL" | CustomerStatus;

function getCustomerId(c: Customer): number {
  return c.id ?? c.customer_id ?? 0;
}

function getProductId(p: ProductItem): number {
  return p.id ?? p.product_id ?? 0;
}

function getProductName(p: ProductItem): string {
  return p.product_name ?? p.name ?? p.part_number;
}

function getSupplierCode(s: {
  supplier_code?: string;
  erp_supplier_code?: string;
}): string {
  return s.supplier_code ?? s.erp_supplier_code ?? "-";
}

function getSupplierPrice(s: RegisteredSupplier): string | null {
  return s.last_purchase_price ?? s.last_quoted_price ?? null;
}

function formatUsd(amount: string | null | undefined): string {
  if (amount === null || amount === undefined || amount === "") {
    return "미등록 (N/A)";
  }
  const num = Number(amount);
  if (Number.isNaN(num)) {
    return `$${amount}`;
  }
  return `$${num.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatTimestamp(iso: string | null | undefined): string {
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

function formatError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    return `${err.code}: ${err.message}`;
  }
  return fallback;
}

function resolveSyncedCountText(res: ErpSyncMasterResponse): string {
  const products =
    res.products_synced ?? res.synced_products ?? res.synced_count ?? null;
  const suppliers =
    res.suppliers_checked ??
    res.suppliers_synced ??
    res.synced_suppliers ??
    null;
  const parts: string[] = [];
  if (products !== null) {
    if (
      res.products_created !== undefined &&
      res.products_updated !== undefined
    ) {
      parts.push(
        `품목 ${products}건 (신규 ${res.products_created} / 갱신 ${res.products_updated})`,
      );
    } else {
      parts.push(`품목 ${products}건`);
    }
  }
  if (suppliers !== null) parts.push(`공급업체 조회 ${suppliers}건`);
  if (parts.length > 0) {
    return `ERP 마스터 동기화 완료 (${parts.join(" · ")})`;
  }
  return res.message || "ERP 마스터 동기화가 완료되었습니다.";
}

function CustomerStatusBadge({ status }: { status: CustomerStatus }) {
  if (status === "ACTIVE") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
        <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
        ACTIVE
      </span>
    );
  }
  if (status === "DRAFT") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800">
        <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
        DRAFT (승인 대기)
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-zinc-200 bg-zinc-100 px-2.5 py-0.5 text-[11px] font-semibold text-zinc-600">
      <span className="h-1.5 w-1.5 rounded-full bg-zinc-400" />
      INACTIVE
    </span>
  );
}

export default function MasterDataPage() {
  const { isManager } = useAuth();
  const [activeTab, setActiveTab] = useState<MasterTab>("customers");

  // -------------------------------------------------------------------------
  // Tab 1: Customers State (SoT: TradeFlow DB)
  // -------------------------------------------------------------------------
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [customersTotal, setCustomersTotal] = useState(0);
  const [customersLoading, setCustomersLoading] = useState(false);
  const [customersError, setCustomersError] = useState<string | null>(null);
  const [customersSuccess, setCustomersSuccess] = useState<string | null>(null);
  const [customerSearch, setCustomerSearch] = useState("");
  const [customerStatusFilter, setCustomerStatusFilter] =
    useState<CustomerStatusFilter>("ALL");

  // Create / Edit Customer Modal
  const [customerModalMode, setCustomerModalMode] = useState<
    "create" | "edit" | null
  >(null);
  const [editingCustomer, setEditingCustomer] = useState<Customer | null>(null);
  const [formCompanyName, setFormCompanyName] = useState("");
  const [formCountry, setFormCountry] = useState("");
  const [formContactName, setFormContactName] = useState("");
  const [formContactEmail, setFormContactEmail] = useState("");
  const [formPhone, setFormPhone] = useState("");
  const [formIncoterms, setFormIncoterms] = useState("FOB Busan");
  const [formPaymentTerms, setFormPaymentTerms] = useState("T/T 30 days");
  const [formStatus, setFormStatus] = useState<CustomerStatus>("ACTIVE");
  const [formNotes, setFormNotes] = useState("");
  const [customerSubmitting, setCustomerSubmitting] = useState(false);
  const [customerModalError, setCustomerModalError] = useState<string | null>(
    null,
  );

  // Approve DRAFT Customer Modal
  const [approvingCustomer, setApprovingCustomer] = useState<Customer | null>(
    null,
  );
  const [approvePaymentTerms, setApprovePaymentTerms] = useState(
    "30% Advance, 70% Prior to Shipment",
  );
  const [approveNotes, setApproveNotes] = useState("");
  const [approveSubmitting, setApproveSubmitting] = useState(false);
  const [approveModalError, setApproveModalError] = useState<string | null>(
    null,
  );

  // -------------------------------------------------------------------------
  // Tab 2: Products & Inventory State
  // -------------------------------------------------------------------------
  const [products, setProducts] = useState<ProductItem[]>([]);
  const [productsTotal, setProductsTotal] = useState(0);
  const [productsLoading, setProductsLoading] = useState(false);
  const [productsError, setProductsError] = useState<string | null>(null);
  const [productsSuccess, setProductsSuccess] = useState<string | null>(null);
  const [productSearch, setProductSearch] = useState("");
  const [syncingMaster, setSyncingMaster] = useState(false);

  // Edit Trade Meta Modal
  const [tradeMetaTarget, setTradeMetaTarget] = useState<ProductItem | null>(
    null,
  );
  const [metaHsCode, setMetaHsCode] = useState("");
  const [metaOriginCountry, setMetaOriginCountry] = useState("");
  const [metaNotes, setMetaNotes] = useState("");
  const [metaSaving, setMetaSaving] = useState(false);
  const [tradeMetaModalError, setTradeMetaModalError] = useState<string | null>(
    null,
  );

  // Product Detail Drawer (Live Inventory + Registered Suppliers)
  const [selectedProductId, setSelectedProductId] = useState<number | null>(
    null,
  );
  const [productDetail, setProductDetail] = useState<ProductDetail | null>(
    null,
  );
  const [productDetailLoading, setProductDetailLoading] = useState(false);
  const [productDetailError, setProductDetailError] = useState<string | null>(
    null,
  );

  // -------------------------------------------------------------------------
  // Tab 3: Suppliers & Purchase Prices State (SoT: Mock ERP)
  // -------------------------------------------------------------------------
  const [erpSuppliers, setErpSuppliers] = useState<ErpSupplierItem[]>([]);
  const [erpPurchasePrices, setErpPurchasePrices] = useState<
    ErpPurchasePriceItem[]
  >([]);
  const [suppliersLoading, setSuppliersLoading] = useState(false);
  const [suppliersError, setSuppliersError] = useState<string | null>(null);
  const [pricePartFilter, setPricePartFilter] = useState("");
  const [priceSupplierFilter, setPriceSupplierFilter] = useState("");

  // -------------------------------------------------------------------------
  // Data Loaders
  // -------------------------------------------------------------------------
  const loadCustomers = useCallback(async () => {
    setCustomersLoading(true);
    setCustomersError(null);
    try {
      const params = new URLSearchParams();
      if (customerSearch.trim()) params.set("q", customerSearch.trim());
      if (customerStatusFilter !== "ALL") {
        params.set("status", customerStatusFilter);
      }
      const query = params.toString();
      const data = await apiFetch<CustomerListResponse>(
        `/api/v1/customers${query ? `?${query}` : ""}`,
      );
      setCustomers(data.items ?? []);
      setCustomersTotal(data.total ?? data.items?.length ?? 0);
    } catch (err) {
      setCustomersError(formatError(err, "고객사 목록을 불러오지 못했습니다."));
    } finally {
      setCustomersLoading(false);
    }
  }, [customerSearch, customerStatusFilter]);

  const loadProducts = useCallback(async () => {
    setProductsLoading(true);
    setProductsError(null);
    try {
      const params = new URLSearchParams();
      if (productSearch.trim()) params.set("q", productSearch.trim());
      const query = params.toString();
      const data = await apiFetch<ProductListResponse>(
        `/api/v1/products${query ? `?${query}` : ""}`,
      );
      setProducts(data.items ?? []);
      setProductsTotal(data.total ?? data.items?.length ?? 0);
    } catch (err) {
      setProductsError(formatError(err, "품목 목록을 불러오지 못했습니다."));
    } finally {
      setProductsLoading(false);
    }
  }, [productSearch]);

  const loadProductDetail = useCallback(async (productId: number) => {
    setSelectedProductId(productId);
    setProductDetailLoading(true);
    setProductDetailError(null);
    try {
      const detail = await apiFetch<ProductDetail>(
        `/api/v1/products/${productId}`,
      );
      setProductDetail(detail);
    } catch (err) {
      setProductDetail(null);
      setProductDetailError(
        formatError(err, "품목 상세 및 실시간 재고 정보를 불러오지 못했습니다."),
      );
    } finally {
      setProductDetailLoading(false);
    }
  }, []);

  const loadSuppliersAndPrices = useCallback(async () => {
    setSuppliersLoading(true);
    setSuppliersError(null);
    try {
      const priceParams = new URLSearchParams();
      if (pricePartFilter.trim()) {
        priceParams.set("part_number", pricePartFilter.trim());
      }
      if (priceSupplierFilter.trim()) {
        priceParams.set("supplier_code", priceSupplierFilter.trim());
      }
      const priceQuery = priceParams.toString();

      const [supData, priceData] = await Promise.all([
        apiFetch<ErpSupplierListResponse>("/api/v1/erp/suppliers"),
        apiFetch<ErpPurchasePriceListResponse>(
          `/api/v1/erp/purchase-prices${priceQuery ? `?${priceQuery}` : ""}`,
        ),
      ]);
      setErpSuppliers(supData.items ?? []);
      setErpPurchasePrices(priceData.items ?? []);
    } catch (err) {
      setSuppliersError(
        formatError(
          err,
          "Mock ERP 공급업체 및 구매단가 이력을 불러오지 못했습니다.",
        ),
      );
    } finally {
      setSuppliersLoading(false);
    }
  }, [pricePartFilter, priceSupplierFilter]);

  useEffect(() => {
    if (activeTab === "customers") {
      const timer = window.setTimeout(() => {
        void loadCustomers();
      }, 150);
      return () => window.clearTimeout(timer);
    }
  }, [activeTab, loadCustomers]);

  useEffect(() => {
    if (activeTab === "products") {
      const timer = window.setTimeout(() => {
        void loadProducts();
      }, 150);
      return () => window.clearTimeout(timer);
    }
  }, [activeTab, loadProducts]);

  useEffect(() => {
    if (activeTab === "suppliers") {
      void loadSuppliersAndPrices();
    }
  }, [activeTab, loadSuppliersAndPrices]);

  // -------------------------------------------------------------------------
  // Customer Actions
  // -------------------------------------------------------------------------
  function closeCustomerModal() {
    setCustomerModalMode(null);
    setEditingCustomer(null);
    setCustomerModalError(null);
  }

  function openCreateCustomerModal() {
    const initialStatus: CustomerStatus = isManager ? "ACTIVE" : "DRAFT";
    setEditingCustomer(null);
    setFormCompanyName("");
    setFormCountry("");
    setFormContactName("");
    setFormContactEmail("");
    setFormPhone("");
    setFormIncoterms("FOB Busan");
    setFormPaymentTerms(
      initialStatus === "DRAFT"
        ? "30% Advance, 70% Prior to Shipment"
        : "T/T 30 days",
    );
    setFormStatus(initialStatus);
    setFormNotes("");
    setCustomerModalError(null);
    setCustomerModalMode("create");
  }

  function openEditCustomerModal(customer: Customer) {
    setEditingCustomer(customer);
    setFormCompanyName(customer.company_name);
    setFormCountry(customer.country ?? "");
    setFormContactName(customer.contact_name ?? "");
    setFormContactEmail(customer.contact_email ?? "");
    setFormPhone(customer.phone ?? "");
    setFormIncoterms(customer.default_incoterms || "FOB Busan");
    setFormPaymentTerms(customer.default_payment_terms || "T/T 30 days");
    setFormStatus(customer.status);
    setFormNotes(customer.notes ?? "");
    setCustomerModalError(null);
    setCustomerModalMode("edit");
  }

  async function handleSaveCustomer(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setCustomerSubmitting(true);
    setCustomerModalError(null);
    setCustomersSuccess(null);

    try {
      if (customerModalMode === "create") {
        const effectiveStatus: CustomerStatus = isManager
          ? formStatus
          : "DRAFT";
        const payload: CreateCustomerRequest = {
          company_name: formCompanyName.trim(),
          country: formCountry.trim() || null,
          contact_name: formContactName.trim() || null,
          contact_email: formContactEmail.trim() || null,
          phone: formPhone.trim() || null,
          default_incoterms: formIncoterms.trim() || "FOB Busan",
          default_payment_terms: formPaymentTerms.trim() || "T/T 30 days",
          status: effectiveStatus,
          notes: formNotes.trim() || null,
        };
        const created = await apiFetch<Customer>("/api/v1/customers", {
          method: "POST",
          body: payload,
        });
        setCustomersSuccess(
          `신규 고객사 '${created.company_name}' (${created.status})가 등록되었습니다.`,
        );
      } else if (customerModalMode === "edit" && editingCustomer) {
        const cid = getCustomerId(editingCustomer);
        const statusLocked =
          editingCustomer.status === "DRAFT" || !isManager;
        const payload: UpdateCustomerRequest = {
          company_name: formCompanyName.trim(),
          country: formCountry.trim() || null,
          contact_name: formContactName.trim() || null,
          contact_email: formContactEmail.trim() || null,
          phone: formPhone.trim() || null,
          default_incoterms: formIncoterms.trim() || "FOB Busan",
          default_payment_terms: formPaymentTerms.trim() || "T/T 30 days",
          notes: formNotes.trim() || null,
        };
        if (!statusLocked) {
          payload.status = formStatus;
        }
        const updated = await apiFetch<Customer>(`/api/v1/customers/${cid}`, {
          method: "PATCH",
          body: payload,
        });
        setCustomersSuccess(
          `고객사 '${updated.company_name}' 정보가 수정되었습니다.`,
        );
      }
      closeCustomerModal();
      await loadCustomers();
    } catch (err) {
      setCustomerModalError(
        formatError(err, "고객사 저장 중 오류가 발생했습니다."),
      );
    } finally {
      setCustomerSubmitting(false);
    }
  }

  function closeApproveModal() {
    setApprovingCustomer(null);
    setApproveModalError(null);
  }

  function openApproveModal(customer: Customer) {
    if (!isManager) return;
    setApprovingCustomer(customer);
    setApprovePaymentTerms(
      customer.default_payment_terms || "30% Advance, 70% Prior to Shipment",
    );
    setApproveNotes(
      customer.notes || "신규 거래처 등록 지침에 따라 결제 조건 확인 후 승인",
    );
    setApproveModalError(null);
  }

  async function handleApproveCustomer(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!isManager || !approvingCustomer) return;
    setApproveSubmitting(true);
    setApproveModalError(null);
    setCustomersSuccess(null);
    try {
      const cid = getCustomerId(approvingCustomer);
      const payload: ApproveCustomerRequest = {
        default_payment_terms:
          approvePaymentTerms.trim() || "30% Advance, 70% Prior to Shipment",
        notes: approveNotes.trim() || null,
      };
      const approved = await apiFetch<Customer>(
        `/api/v1/customers/${cid}/approve`,
        {
          method: "POST",
          body: payload,
        },
      );
      setCustomersSuccess(
        `고객사 '${approved.company_name}'가 ACTIVE 상태로 승인되었습니다.`,
      );
      closeApproveModal();
      await loadCustomers();
    } catch (err) {
      setApproveModalError(
        formatError(err, "고객사 승인 처리 중 오류가 발생했습니다."),
      );
    } finally {
      setApproveSubmitting(false);
    }
  }

  // -------------------------------------------------------------------------
  // Product Actions
  // -------------------------------------------------------------------------
  async function handleSyncErpMaster() {
    setSyncingMaster(true);
    setProductsError(null);
    setProductsSuccess(null);
    try {
      const res = await apiFetch<ErpSyncMasterResponse>(
        "/api/v1/erp/sync/master",
        { method: "POST" },
      );
      setProductsSuccess(resolveSyncedCountText(res));
      await loadProducts();
      if (selectedProductId !== null) {
        await loadProductDetail(selectedProductId);
      }
    } catch (err) {
      setProductsError(
        formatError(err, "Mock ERP 마스터 동기화 중 오류가 발생했습니다."),
      );
    } finally {
      setSyncingMaster(false);
    }
  }

  function closeTradeMetaModal() {
    setTradeMetaTarget(null);
    setTradeMetaModalError(null);
  }

  function openTradeMetaModal(product: ProductItem) {
    setTradeMetaTarget(product);
    setMetaHsCode(product.hs_code ?? "");
    setMetaOriginCountry(product.origin_country ?? "");
    setMetaNotes(product.trade_meta_notes ?? product.notes ?? "");
    setTradeMetaModalError(null);
  }

  async function handleSaveTradeMeta(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!tradeMetaTarget) return;
    setMetaSaving(true);
    setTradeMetaModalError(null);
    setProductsSuccess(null);
    try {
      const pid = getProductId(tradeMetaTarget);
      const payload: UpdateProductTradeMetaRequest = {
        hs_code: metaHsCode.trim(),
        origin_country: metaOriginCountry.trim(),
        notes: metaNotes.trim() || null,
      };
      await apiFetch<ProductItem>(`/api/v1/products/${pid}/trade-meta`, {
        method: "PATCH",
        body: payload,
      });
      setProductsSuccess(
        `'${tradeMetaTarget.part_number}' 무역 메타정보(HS: ${payload.hs_code}, 원산지: ${payload.origin_country})가 저장되었습니다.`,
      );
      closeTradeMetaModal();
      await loadProducts();
      if (selectedProductId === pid) {
        await loadProductDetail(pid);
      }
    } catch (err) {
      setTradeMetaModalError(
        formatError(err, "무역 메타정보 수정 중 오류가 발생했습니다."),
      );
    } finally {
      setMetaSaving(false);
    }
  }

  return (
    <div className="space-y-5">
      {/* Tabs & Source of Truth Banner */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex flex-wrap rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
          <button
            type="button"
            onClick={() => setActiveTab("customers")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "customers"
                ? "bg-[#0f172a] text-white"
                : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Building2 className="h-3.5 w-3.5" />
            해외 고객사 (Customers)
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("products")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "products"
                ? "bg-[#0f172a] text-white"
                : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Package className="h-3.5 w-3.5" />
            품목 및 재고 (Products)
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("suppliers")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "suppliers"
                ? "bg-[#0f172a] text-white"
                : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Factory className="h-3.5 w-3.5" />
            공급업체 · 구매단가 (Suppliers)
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-[11px]">
          <span className="inline-flex items-center gap-1 rounded-full border border-sky-200 bg-sky-50 px-2.5 py-1 font-medium text-sky-800">
            <Database className="h-3 w-3" />
            ERP 원본: 품목 기본·단위(unit)·재고·공급업체·단가
          </span>
          <span className="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-1 font-medium text-indigo-800">
            TradeFlow 원본: 고객사·HS코드·원산지
          </span>
        </div>
      </div>

      {/* =================================================================== */}
      {/* TAB 1: CUSTOMERS (TradeFlow DB SoT)                                 */}
      {/* =================================================================== */}
      {activeTab === "customers" && (
        <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                해외 고객사 마스터 (SoT: TradeFlow AI DB)
              </h2>
              <p className="text-xs text-slate-500">
                고객사 정보는 ERP로 전송되지 않으며, AI Agent 또는 담당자가
                등록한 `DRAFT` 고객사는 `MANAGER` 승인 후 `ACTIVE`로 전환됩니다.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void loadCustomers()}
                disabled={customersLoading}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${customersLoading ? "animate-spin" : ""}`}
                />
                새로고침
              </button>
              <button
                type="button"
                onClick={openCreateCustomerModal}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800"
              >
                <Plus className="h-3.5 w-3.5" />
                신규 고객사 등록
              </button>
            </div>
          </div>

          <div className="space-y-4 p-6">
            {/* Search & Status Filters */}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="relative w-full max-w-sm">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                <input
                  type="text"
                  value={customerSearch}
                  onChange={(e) => setCustomerSearch(e.target.value)}
                  placeholder="고객사명, 국가, 담당자 검색..."
                  className="w-full rounded-lg border border-slate-200 bg-white py-2 pl-8 pr-3 text-xs text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                {(["ALL", "ACTIVE", "DRAFT", "INACTIVE"] as const).map(
                  (statusKey) => (
                    <button
                      key={statusKey}
                      type="button"
                      onClick={() => setCustomerStatusFilter(statusKey)}
                      className={`rounded-md px-2.5 py-1.5 text-xs font-medium transition ${
                        customerStatusFilter === statusKey
                          ? "bg-slate-900 text-white"
                          : "border border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                      }`}
                    >
                      {statusKey === "ALL" ? "전체" : statusKey}
                    </button>
                  ),
                )}
                <span className="ml-2 text-xs text-slate-500">
                  총 <strong className="text-slate-900">{customersTotal}</strong>
                  건
                </span>
              </div>
            </div>

            {customersError && (
              <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>{customersError}</span>
              </div>
            )}

            {customersSuccess && (
              <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-700">
                <CheckCircle2 className="h-4 w-4 shrink-0" />
                <span>{customersSuccess}</span>
              </div>
            )}

            {/* Customers Table */}
            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="bg-slate-50 font-semibold text-slate-600">
                  <tr>
                    <th className="px-4 py-3">고객사명</th>
                    <th className="px-4 py-3">국가</th>
                    <th className="px-4 py-3">담당자 / 이메일</th>
                    <th className="px-4 py-3">기본 인코텀즈</th>
                    <th className="px-4 py-3">기본 결제조건</th>
                    <th className="px-4 py-3">상태</th>
                    <th className="px-4 py-3 text-right">관리</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {customersLoading && customers.length === 0 ? (
                    <tr>
                      <td
                        colSpan={7}
                        className="px-4 py-10 text-center text-slate-500"
                      >
                        <Loader2 className="mx-auto h-5 w-5 animate-spin text-sky-600" />
                        <p className="mt-2">고객사 목록을 불러오는 중...</p>
                      </td>
                    </tr>
                  ) : customers.length === 0 ? (
                    <tr>
                      <td
                        colSpan={7}
                        className="px-4 py-10 text-center text-slate-500"
                      >
                        조건에 일치하는 고객사가 없습니다.
                      </td>
                    </tr>
                  ) : (
                    customers.map((customer) => {
                      const cid = getCustomerId(customer);
                      const isNonFob =
                        customer.default_incoterms &&
                        !customer.default_incoterms
                          .toUpperCase()
                          .startsWith("FOB");
                      return (
                        <tr key={cid} className="hover:bg-slate-50/70">
                          <td className="px-4 py-3">
                            <div className="font-semibold text-slate-900">
                              {customer.company_name}
                            </div>
                            {customer.notes && (
                              <div className="mt-0.5 max-w-xs truncate text-[11px] text-slate-500">
                                {customer.notes}
                              </div>
                            )}
                          </td>
                          <td className="px-4 py-3 text-slate-700">
                            {customer.country || "-"}
                          </td>
                          <td className="px-4 py-3 text-slate-600">
                            <div>{customer.contact_name || "-"}</div>
                            {customer.contact_email && (
                              <div className="text-[11px] text-slate-400">
                                {customer.contact_email}
                              </div>
                            )}
                          </td>
                          <td className="px-4 py-3">
                            <span className="font-medium text-slate-800">
                              {customer.default_incoterms}
                            </span>
                            {isNonFob && (
                              <span
                                title="비-FOB 조건: 견적 시 운임·보험료 수동 부대비용 확인 필요"
                                className="ml-1.5 inline-flex items-center rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700"
                              >
                                수동 부대비용
                              </span>
                            )}
                          </td>
                          <td className="px-4 py-3 text-slate-700">
                            {customer.default_payment_terms}
                          </td>
                          <td className="px-4 py-3">
                            <CustomerStatusBadge status={customer.status} />
                          </td>
                          <td className="px-4 py-3 text-right">
                            <div className="inline-flex items-center gap-1.5">
                              {customer.status === "DRAFT" && (
                                <button
                                  type="button"
                                  disabled={!isManager}
                                  title={
                                    isManager
                                      ? "DRAFT 고객사를 ACTIVE로 승인"
                                      : "MANAGER 권한이 필요합니다"
                                  }
                                  onClick={() => openApproveModal(customer)}
                                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                                    isManager
                                      ? "bg-indigo-600 text-white hover:bg-indigo-700"
                                      : "cursor-not-allowed border border-slate-200 bg-slate-100 text-slate-400"
                                  }`}
                                >
                                  {isManager ? (
                                    <ShieldCheck className="h-3.5 w-3.5" />
                                  ) : (
                                    <Lock className="h-3 w-3" />
                                  )}
                                  승인 (ACTIVE)
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() => openEditCustomerModal(customer)}
                                className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
                              >
                                <Edit3 className="h-3 w-3" />
                                수정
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
          </div>
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 2: PRODUCTS & INVENTORY (Mock ERP SoT + TradeFlow Trade Meta)   */}
      {/* =================================================================== */}
      {activeTab === "products" && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  품목 마스터 · 무역 메타(HS/원산지) · 실시간 ERP 재고
                </h2>
                <p className="text-xs text-slate-500">
                  `part_number`, `product_name`, `category`, `unit` 및 재고는
                  Mock ERP 원본(읽기 전용)이며, `hs_code`와 `origin_country`는
                  TradeFlow DB에 보존되어 ERP 재동기화 후에도 유지됩니다.
                </p>
              </div>
              <button
                type="button"
                onClick={() => void handleSyncErpMaster()}
                disabled={syncingMaster}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${syncingMaster ? "animate-spin" : ""}`}
                />
                {syncingMaster ? "동기화 중..." : "ERP 마스터 동기화"}
              </button>
            </div>

            <div className="space-y-4 p-6">
              {/* Fuzzy Search Bar */}
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="relative w-full max-w-md">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                  <input
                    type="text"
                    value={productSearch}
                    onChange={(e) => setProductSearch(e.target.value)}
                    placeholder="품번/품명 검색 (예: HP200A)"
                    className="w-full rounded-lg border border-slate-200 bg-white py-2 pl-8 pr-3 text-xs text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none"
                  />
                </div>
                <div className="text-xs text-slate-500">
                  행 클릭 시 우측에서 실시간 Mock ERP 가용재고 및 등록
                  공급업체를 조회합니다 · 총{" "}
                  <strong className="text-slate-900">{productsTotal}</strong>건
                </div>
              </div>

              {productsError && (
                <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{productsError}</span>
                </div>
              )}

              {productsSuccess && (
                <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-700">
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                  <span>{productsSuccess}</span>
                </div>
              )}

              {/* Products Table with clear SoT Column Groups */}
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-200 text-[10px] font-bold uppercase tracking-wide">
                      <th
                        colSpan={4}
                        className="bg-sky-50/80 px-4 py-1.5 text-sky-800"
                      >
                        Mock ERP 원본 (Read-Only)
                      </th>
                      <th
                        colSpan={3}
                        className="border-l border-slate-200 bg-indigo-50/80 px-4 py-1.5 text-indigo-800"
                      >
                        TradeFlow DB 원본 (Editable Trade Meta)
                      </th>
                    </tr>
                    <tr className="bg-slate-50 font-semibold text-slate-600">
                      <th className="px-4 py-3">품번 (Part No.)</th>
                      <th className="px-4 py-3">품명</th>
                      <th className="px-4 py-3">카테고리</th>
                      <th className="px-4 py-3">단위 (Unit)</th>
                      <th className="border-l border-slate-200 px-4 py-3">
                        HS 코드
                      </th>
                      <th className="px-4 py-3">원산지</th>
                      <th className="px-4 py-3 text-right">작업</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {productsLoading && products.length === 0 ? (
                      <tr>
                        <td
                          colSpan={7}
                          className="px-4 py-10 text-center text-slate-500"
                        >
                          <Loader2 className="mx-auto h-5 w-5 animate-spin text-sky-600" />
                          <p className="mt-2">품목 목록을 불러오는 중...</p>
                        </td>
                      </tr>
                    ) : products.length === 0 ? (
                      <tr>
                        <td
                          colSpan={7}
                          className="px-4 py-10 text-center text-slate-500"
                        >
                          동기화된 품목이 없습니다. 상단의{" "}
                          <strong>ERP 마스터 동기화</strong> 버튼을 눌러
                          품목을 불러오세요.
                        </td>
                      </tr>
                    ) : (
                      products.map((product) => {
                        const pid = getProductId(product);
                        const isSelected = selectedProductId === pid;
                        return (
                          <tr
                            key={pid}
                            onClick={() => void loadProductDetail(pid)}
                            className={`cursor-pointer transition ${
                              isSelected
                                ? "bg-sky-50/70"
                                : "hover:bg-slate-50/80"
                            }`}
                          >
                            <td className="px-4 py-3 font-mono font-semibold text-slate-900">
                              {product.part_number}
                            </td>
                            <td className="px-4 py-3">
                              <div className="font-medium text-slate-900">
                                {getProductName(product)}
                              </div>
                              {product.manufacturer && (
                                <div className="text-[11px] text-slate-400">
                                  {product.manufacturer}
                                </div>
                              )}
                            </td>
                            <td className="px-4 py-3 text-slate-600">
                              {product.category || "-"}
                            </td>
                            <td className="px-4 py-3">
                              <span className="inline-flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-medium text-slate-700">
                                {product.unit}
                              </span>
                            </td>
                            <td className="border-l border-slate-100 px-4 py-3 font-mono text-indigo-900">
                              {product.hs_code ? (
                                product.hs_code
                              ) : (
                                <span className="text-amber-600">미설정</span>
                              )}
                            </td>
                            <td className="px-4 py-3 text-slate-800">
                              {product.origin_country ? (
                                product.origin_country
                              ) : (
                                <span className="text-amber-600">미설정</span>
                              )}
                            </td>
                            <td
                              className="px-4 py-3 text-right"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <div className="inline-flex items-center gap-1.5">
                                <button
                                  type="button"
                                  onClick={() => void loadProductDetail(pid)}
                                  className="rounded-md border border-sky-200 bg-sky-50 px-2.5 py-1 text-[11px] font-medium text-sky-800 hover:bg-sky-100"
                                >
                                  실시간 재고
                                </button>
                                <button
                                  type="button"
                                  onClick={() => openTradeMetaModal(product)}
                                  className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-[11px] font-semibold text-indigo-700 hover:bg-indigo-100"
                                >
                                  <Edit3 className="h-3 w-3" />
                                  무역 정보 수정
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
            </div>
          </div>

          {/* Product Detail Drawer / Slide-over Panel */}
          {selectedProductId !== null && (
            <div className="rounded-xl border border-sky-200 bg-white shadow-sm">
              <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50/80 px-6 py-3.5">
                <div className="flex items-center gap-2">
                  <Package className="h-4 w-4 text-sky-600" />
                  <h3 className="text-sm font-bold text-slate-900">
                    품목 상세 · 실시간 ERP 재고 및 등록 공급업체
                  </h3>
                  {productDetail && (
                    <span className="rounded bg-slate-900 px-2 py-0.5 font-mono text-[11px] font-semibold text-white">
                      {productDetail.part_number}
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void loadProductDetail(selectedProductId)}
                    disabled={productDetailLoading}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${productDetailLoading ? "animate-spin" : ""}`}
                    />
                    재고 재조회
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedProductId(null);
                      setProductDetail(null);
                    }}
                    className="rounded-md p-1 text-slate-400 hover:bg-slate-200 hover:text-slate-700"
                    aria-label="상세 패널 닫기"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>

              <div className="p-6">
                {productDetailLoading ? (
                  <div className="flex items-center justify-center py-8 text-xs text-slate-500">
                    <Loader2 className="mr-2 h-4 w-4 animate-spin text-sky-600" />
                    Mock ERP 실시간 재고 및 공급업체 정보를 조회하는 중...
                  </div>
                ) : productDetailError ? (
                  <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
                    <AlertCircle className="h-4 w-4 shrink-0" />
                    <span>{productDetailError}</span>
                  </div>
                ) : productDetail ? (
                  <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
                    {/* Left: Basic Info + Realtime Inventory */}
                    <div className="space-y-4 lg:col-span-5">
                      <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-4">
                        <div className="text-xs font-bold text-slate-900">
                          {getProductName(productDetail)}
                        </div>
                        <p className="mt-1 text-[11px] text-slate-500">
                          {productDetail.specification ??
                            productDetail.spec ??
                            "규격 정보 없음"}
                        </p>
                        <dl className="mt-3 grid grid-cols-2 gap-2 text-[11px]">
                          <div>
                            <dt className="text-slate-400">제조사 (ERP)</dt>
                            <dd className="font-medium text-slate-800">
                              {productDetail.manufacturer || "-"}
                            </dd>
                          </div>
                          <div>
                            <dt className="text-slate-400">단위 (ERP)</dt>
                            <dd className="font-mono font-medium text-slate-800">
                              {productDetail.unit}
                            </dd>
                          </div>
                          <div>
                            <dt className="text-indigo-500">
                              HS 코드 (TradeFlow)
                            </dt>
                            <dd className="font-mono font-semibold text-indigo-900">
                              {productDetail.hs_code || "미설정"}
                            </dd>
                          </div>
                          <div>
                            <dt className="text-indigo-500">
                              원산지 (TradeFlow)
                            </dt>
                            <dd className="font-semibold text-indigo-900">
                              {productDetail.origin_country || "미설정"}
                            </dd>
                          </div>
                        </dl>
                      </div>

                      <div className="rounded-lg border border-sky-200 bg-sky-50/50 p-4">
                        <div className="flex items-center justify-between">
                          <span className="text-xs font-bold text-sky-950">
                            실시간 ERP 가용재고 (Live)
                          </span>
                          {productDetail.realtime_inventory ? (
                            productDetail.realtime_inventory.available_qty >
                            0 ? (
                              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-800">
                                재고 보유
                              </span>
                            ) : (
                              <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-800">
                                재고 부족 (조달 필요)
                              </span>
                            )
                          ) : null}
                        </div>

                        {productDetail.realtime_inventory ? (
                          <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
                            <div className="rounded-md bg-white p-2.5 text-center shadow-xs">
                              <div className="text-[10px] text-slate-400">
                                보유 (On Hand)
                              </div>
                              <div className="mt-0.5 text-base font-bold text-slate-900">
                                {productDetail.realtime_inventory.on_hand_qty}
                              </div>
                            </div>
                            <div className="rounded-md bg-white p-2.5 text-center shadow-xs">
                              <div className="text-[10px] text-slate-400">
                                예약 (Reserved)
                              </div>
                              <div className="mt-0.5 text-base font-bold text-slate-700">
                                {productDetail.realtime_inventory.reserved_qty}
                              </div>
                            </div>
                            <div className="rounded-md bg-white p-2.5 text-center shadow-xs">
                              <div className="text-[10px] text-slate-400">
                                가용 (Available)
                              </div>
                              <div
                                className={`mt-0.5 text-base font-bold ${
                                  productDetail.realtime_inventory
                                    .available_qty > 0
                                    ? "text-emerald-600"
                                    : "text-amber-600"
                                }`}
                              >
                                {productDetail.realtime_inventory.available_qty}
                              </div>
                            </div>
                            <div className="rounded-md bg-white p-2.5 text-center shadow-xs">
                              <div className="text-[10px] text-slate-400">
                                평균 구매단가
                              </div>
                              <div className="mt-0.5 text-xs font-bold text-slate-900">
                                {formatUsd(
                                  productDetail.realtime_inventory
                                    .avg_purchase_price,
                                )}
                              </div>
                            </div>
                          </div>
                        ) : (
                          <p className="mt-2 text-xs text-amber-700">
                            {productDetail.erp_available === false
                              ? "Mock ERP 연결이 일시적으로 불가하여 실시간 재고를 불러오지 못했습니다. 캐시된 마스터 정보만 표시됩니다."
                              : "실시간 재고 정보를 가져올 수 없습니다."}
                          </p>
                        )}
                      </div>
                    </div>

                    {/* Right: Registered Suppliers */}
                    <div className="lg:col-span-7">
                      <div className="h-full rounded-lg border border-slate-200 p-4">
                        <div className="mb-3 flex items-center justify-between">
                          <h4 className="text-xs font-bold text-slate-900">
                            등록 공급업체 (Mock ERP 매핑)
                          </h4>
                          <span className="text-[11px] text-slate-500">
                            {(productDetail.registered_suppliers ?? []).length}
                            개사
                          </span>
                        </div>

                        {(productDetail.registered_suppliers ?? []).length ===
                        0 ? (
                          <div className="flex items-start gap-3 rounded-lg border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900">
                            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                            <div>
                              <div className="font-bold">
                                등록 공급업체 없음
                              </div>
                              <p className="mt-1 text-[11px] text-amber-800">
                                해당 품목(`{productDetail.part_number}`)은 Mock
                                ERP에 등록된 공급업체 및 과거 구매단가가
                                없습니다. AI Agent 실행 시{" "}
                                <strong>UNREGISTERED_PRICE_OR_SUPPLIER</strong>{" "}
                                확인 요청 분기가 트리거됩니다.
                              </p>
                            </div>
                          </div>
                        ) : (
                          <div className="overflow-x-auto rounded-lg border border-slate-200">
                            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                              <thead className="bg-slate-50 font-semibold text-slate-600">
                                <tr>
                                  <th className="px-3 py-2.5">코드</th>
                                  <th className="px-3 py-2.5">공급업체명</th>
                                  <th className="px-3 py-2.5">리드타임</th>
                                  <th className="px-3 py-2.5 text-right">
                                    최근 구매단가 (USD)
                                  </th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-slate-100 bg-white">
                                {(productDetail.registered_suppliers ?? []).map(
                                  (sup, idx) => (
                                    <tr key={`${getSupplierCode(sup)}-${idx}`}>
                                      <td className="px-3 py-2.5 font-mono font-semibold text-slate-900">
                                        {getSupplierCode(sup)}
                                        {sup.is_preferred && (
                                          <span className="ml-1.5 rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700">
                                            선호
                                          </span>
                                        )}
                                      </td>
                                      <td className="px-3 py-2.5 font-medium text-slate-800">
                                        {sup.supplier_name}
                                      </td>
                                      <td className="px-3 py-2.5 text-slate-700">
                                        {sup.lead_time_days ??
                                          sup.default_lead_time_days ??
                                          "-"}
                                        일
                                      </td>
                                      <td className="px-3 py-2.5 text-right font-mono font-semibold text-slate-900">
                                        {formatUsd(getSupplierPrice(sup))}
                                      </td>
                                    </tr>
                                  ),
                                )}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                ) : null}
              </div>
            </div>
          )}
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 3: SUPPLIERS & PURCHASE PRICES (Mock ERP SoT, Read-Only)        */}
      {/* =================================================================== */}
      {activeTab === "suppliers" && (
        <div className="space-y-5">
          {/* Explicit Read-Only Policy Banner */}
          <div className="flex items-start gap-2.5 rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-xs text-sky-900">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-600" />
            <div>
              <strong>읽기 전용 (Mock ERP SoT):</strong> 공급업체 마스터 원본은
              Mock ERP이며, 신규 공급업체 등록은 MVP 범위 밖입니다.
            </div>
          </div>

          {suppliersError && (
            <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{suppliersError}</span>
            </div>
          )}

          {/* Suppliers Master List */}
          <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  등록 공급업체 목록 (Mock ERP `/erp/v1/suppliers`)
                </h2>
                <p className="text-xs text-slate-500">
                  품목 조달 시 견적 요청(SRFQ) 및 단가 비교 대상 공급업체 원장
                </p>
              </div>
              <button
                type="button"
                onClick={() => void loadSuppliersAndPrices()}
                disabled={suppliersLoading}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${suppliersLoading ? "animate-spin" : ""}`}
                />
                새로고침
              </button>
            </div>

            <div className="p-6">
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead className="bg-slate-50 font-semibold text-slate-600">
                    <tr>
                      <th className="px-4 py-3">공급업체 코드</th>
                      <th className="px-4 py-3">공급업체명</th>
                      <th className="px-4 py-3">국가</th>
                      <th className="px-4 py-3">연락처 이메일</th>
                      <th className="px-4 py-3">기본 리드타임</th>
                      <th className="px-4 py-3">매핑 품목 수</th>
                      <th className="px-4 py-3">상태</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {suppliersLoading && erpSuppliers.length === 0 ? (
                      <tr>
                        <td
                          colSpan={7}
                          className="px-4 py-8 text-center text-slate-500"
                        >
                          <Loader2 className="mx-auto h-5 w-5 animate-spin text-sky-600" />
                        </td>
                      </tr>
                    ) : erpSuppliers.length === 0 ? (
                      <tr>
                        <td
                          colSpan={7}
                          className="px-4 py-8 text-center text-slate-500"
                        >
                          조회된 공급업체가 없습니다.
                        </td>
                      </tr>
                    ) : (
                      erpSuppliers.map((sup) => (
                        <tr key={sup.id} className="hover:bg-slate-50/70">
                          <td className="px-4 py-3 font-mono font-semibold text-slate-900">
                            {getSupplierCode(sup)}
                          </td>
                          <td className="px-4 py-3 font-semibold text-slate-900">
                            {sup.supplier_name}
                          </td>
                          <td className="px-4 py-3 text-slate-700">
                            {sup.country || "-"}
                          </td>
                          <td className="px-4 py-3 text-slate-600">
                            {sup.contact_email || "-"}
                          </td>
                          <td className="px-4 py-3 font-medium text-slate-800">
                            {sup.default_lead_time_days}일
                          </td>
                          <td className="px-4 py-3">
                            <span className="inline-flex items-center rounded-full bg-sky-50 px-2.5 py-0.5 text-[11px] font-semibold text-sky-800">
                              {sup.product_count ?? 0}개 품목
                            </span>
                          </td>
                          <td className="px-4 py-3">
                            <span
                              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                                sup.is_active
                                  ? "bg-emerald-50 text-emerald-700"
                                  : "bg-zinc-100 text-zinc-500"
                              }`}
                            >
                              {sup.is_active ? "활성" : "비활성"}
                            </span>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>

          {/* Purchase Price History Table */}
          <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  구매단가 이력 (Mock ERP `/erp/v1/purchase-prices`)
                </h2>
                <p className="text-xs text-slate-500">
                  단일 통화 USD 기준 과거 참고 단가 및 발주 연계 이력
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={pricePartFilter}
                  onChange={(e) => setPricePartFilter(e.target.value)}
                  placeholder="품번 필터 (예: HP-200)"
                  className="w-36 rounded-md border border-slate-200 px-2.5 py-1.5 text-xs focus:border-sky-500 focus:outline-none"
                />
                <select
                  value={priceSupplierFilter}
                  onChange={(e) => setPriceSupplierFilter(e.target.value)}
                  className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs focus:border-sky-500 focus:outline-none"
                >
                  <option value="">전체 공급업체</option>
                  {erpSuppliers.map((sup) => {
                    const code = getSupplierCode(sup);
                    return (
                      <option key={sup.id} value={code}>
                        {code} — {sup.supplier_name}
                      </option>
                    );
                  })}
                </select>
              </div>
            </div>

            <div className="p-6">
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead className="bg-slate-50 font-semibold text-slate-600">
                    <tr>
                      <th className="px-4 py-3">적용일</th>
                      <th className="px-4 py-3">품번</th>
                      <th className="px-4 py-3">공급업체</th>
                      <th className="px-4 py-3 text-right">구매단가 (USD)</th>
                      <th className="px-4 py-3">출처</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {suppliersLoading && erpPurchasePrices.length === 0 ? (
                      <tr>
                        <td
                          colSpan={5}
                          className="px-4 py-8 text-center text-slate-500"
                        >
                          <Loader2 className="mx-auto h-5 w-5 animate-spin text-sky-600" />
                        </td>
                      </tr>
                    ) : erpPurchasePrices.length === 0 ? (
                      <tr>
                        <td
                          colSpan={5}
                          className="px-4 py-8 text-center text-slate-500"
                        >
                          조건에 일치하는 구매단가 이력이 없습니다.
                        </td>
                      </tr>
                    ) : (
                      erpPurchasePrices.map((row) => (
                        <tr key={row.id} className="hover:bg-slate-50/70">
                          <td className="px-4 py-3 font-mono text-slate-700">
                            {row.effective_date}
                          </td>
                          <td className="px-4 py-3 font-mono font-semibold text-slate-900">
                            {row.part_number}
                          </td>
                          <td className="px-4 py-3">
                            <span className="font-mono font-semibold text-slate-800">
                              {getSupplierCode(row)}
                            </span>
                            <span className="ml-1.5 text-slate-600">
                              {row.supplier_name}
                            </span>
                          </td>
                          <td className="px-4 py-3 text-right font-mono font-semibold text-slate-900">
                            {formatUsd(row.unit_price)}{" "}
                            <span className="text-[10px] font-normal text-slate-400">
                              {row.currency}
                            </span>
                          </td>
                          <td className="px-4 py-3 text-slate-500">
                            {row.source_po_id
                              ? `ERP PO #${row.source_po_id}`
                              : "기준 / 선정 단가"}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* =================================================================== */}
      {/* MODAL 1: Create / Edit Customer                                     */}
      {/* =================================================================== */}
      {customerModalMode && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4">
          <div className="w-full max-w-lg rounded-xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
              <h3 className="text-sm font-bold text-slate-900">
                {customerModalMode === "create"
                  ? "신규 해외 고객사 등록"
                  : "고객사 정보 수정"}
              </h3>
              <button
                type="button"
                onClick={closeCustomerModal}
                className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handleSaveCustomer} className="space-y-3.5 p-5">
              {customerModalError && (
                <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{customerModalError}</span>
                </div>
              )}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="sm:col-span-2">
                  <label className="block text-[11px] font-semibold text-slate-700">
                    고객사명 *
                  </label>
                  <input
                    type="text"
                    required
                    value={formCompanyName}
                    onChange={(e) => setFormCompanyName(e.target.value)}
                    placeholder="예: Nordic Shipyards AS"
                    className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-slate-700">
                    국가
                  </label>
                  <input
                    type="text"
                    value={formCountry}
                    onChange={(e) => setFormCountry(e.target.value)}
                    placeholder="예: Norway"
                    className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-slate-700">
                    상태
                  </label>
                  {(() => {
                    const isCreateStaffLocked =
                      customerModalMode === "create" && !isManager;
                    const isEditDraftLocked =
                      customerModalMode === "edit" &&
                      editingCustomer?.status === "DRAFT";
                    const isEditStaffLocked =
                      customerModalMode === "edit" && !isManager;
                    const statusDisabled =
                      isCreateStaffLocked ||
                      isEditDraftLocked ||
                      isEditStaffLocked;

                    return (
                      <>
                        <select
                          value={isCreateStaffLocked ? "DRAFT" : formStatus}
                          disabled={statusDisabled}
                          onChange={(e) => {
                            const next = e.target.value as CustomerStatus;
                            setFormStatus(next);
                            if (
                              customerModalMode === "create" &&
                              next === "DRAFT" &&
                              formPaymentTerms === "T/T 30 days"
                            ) {
                              setFormPaymentTerms(
                                "30% Advance, 70% Prior to Shipment",
                              );
                            }
                          }}
                          className="mt-1 w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-600"
                        >
                          <option
                            value="ACTIVE"
                            disabled={isCreateStaffLocked || isEditDraftLocked}
                          >
                            ACTIVE (정상 거래)
                          </option>
                          <option value="DRAFT">
                            DRAFT (신규 초안 · 승인 대기)
                          </option>
                          {customerModalMode === "edit" && (
                            <option value="INACTIVE">INACTIVE (비활성)</option>
                          )}
                        </select>
                        {isCreateStaffLocked && (
                          <p className="mt-1 text-[11px] text-amber-700">
                            STAFF는 DRAFT로만 등록 가능하며, 활성화는 MANAGER
                            승인이 필요합니다.
                          </p>
                        )}
                        {isEditDraftLocked && (
                          <p className="mt-1 text-[11px] text-amber-700">
                            DRAFT 고객사의 상태 변경은 불가합니다. 활성화는
                            목록의 MANAGER 전용 &apos;승인 (ACTIVE)&apos;
                            버튼을 사용해 주세요.
                          </p>
                        )}
                        {!isEditDraftLocked && isEditStaffLocked && (
                          <p className="mt-1 text-[11px] text-amber-700">
                            고객사 상태 변경은 MANAGER 권한이 필요합니다.
                          </p>
                        )}
                      </>
                    );
                  })()}
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-slate-700">
                    담당자명
                  </label>
                  <input
                    type="text"
                    value={formContactName}
                    onChange={(e) => setFormContactName(e.target.value)}
                    placeholder="예: Henrik Solberg"
                    className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-slate-700">
                    이메일
                  </label>
                  <input
                    type="email"
                    value={formContactEmail}
                    onChange={(e) => setFormContactEmail(e.target.value)}
                    placeholder="procurement@nordic.example"
                    className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-slate-700">
                    전화번호
                  </label>
                  <input
                    type="text"
                    value={formPhone}
                    onChange={(e) => setFormPhone(e.target.value)}
                    placeholder="+47-00-000-000"
                    className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-slate-700">
                    기본 인코텀즈
                  </label>
                  <input
                    type="text"
                    value={formIncoterms}
                    onChange={(e) => setFormIncoterms(e.target.value)}
                    placeholder="FOB Busan"
                    className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="block text-[11px] font-semibold text-slate-700">
                    기본 결제조건
                  </label>
                  <input
                    type="text"
                    value={formPaymentTerms}
                    onChange={(e) => setFormPaymentTerms(e.target.value)}
                    placeholder="T/T 30 days"
                    className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="block text-[11px] font-semibold text-slate-700">
                    비고
                  </label>
                  <textarea
                    rows={2}
                    value={formNotes}
                    onChange={(e) => setFormNotes(e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                  />
                </div>
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={closeCustomerModal}
                  className="rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  취소
                </button>
                <button
                  type="submit"
                  disabled={customerSubmitting}
                  className="inline-flex items-center gap-1.5 rounded-md bg-[#0f172a] px-4 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
                >
                  {customerSubmitting && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  {customerModalMode === "create" ? "등록" : "저장"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* =================================================================== */}
      {/* MODAL 2: Approve DRAFT Customer (MANAGER Only)                      */}
      {/* =================================================================== */}
      {approvingCustomer && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4">
          <div className="w-full max-w-md rounded-xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
              <div className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-indigo-600" />
                <h3 className="text-sm font-bold text-slate-900">
                  DRAFT 신규 고객사 승인 (MANAGER)
                </h3>
              </div>
              <button
                type="button"
                onClick={closeApproveModal}
                className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handleApproveCustomer} className="space-y-3.5 p-5">
              {approveModalError && (
                <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{approveModalError}</span>
                </div>
              )}
              <div className="rounded-lg border border-indigo-100 bg-indigo-50/70 p-3 text-xs text-indigo-900">
                <div className="font-bold">
                  {approvingCustomer.company_name}
                </div>
                <div className="mt-0.5 text-[11px] text-indigo-700">
                  국가: {approvingCustomer.country || "-"} · 승인 시 상태가{" "}
                  <strong>ACTIVE</strong>로 전환됩니다.
                </div>
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700">
                  확정 결제조건
                </label>
                <input
                  type="text"
                  required
                  value={approvePaymentTerms}
                  onChange={(e) => setApprovePaymentTerms(e.target.value)}
                  className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700">
                  승인 메모
                </label>
                <textarea
                  rows={2}
                  value={approveNotes}
                  onChange={(e) => setApproveNotes(e.target.value)}
                  className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={closeApproveModal}
                  className="rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  취소
                </button>
                <button
                  type="submit"
                  disabled={approveSubmitting}
                  className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
                >
                  {approveSubmitting && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  ACTIVE 승인 확정
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* =================================================================== */}
      {/* MODAL 3: Edit Product Trade Metadata (HS Code & Origin Country)     */}
      {/* =================================================================== */}
      {tradeMetaTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4">
          <div className="w-full max-w-md rounded-xl border border-slate-200 bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
              <h3 className="text-sm font-bold text-slate-900">
                무역 메타정보 수정 (SoT: TradeFlow DB)
              </h3>
              <button
                type="button"
                onClick={closeTradeMetaModal}
                className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handleSaveTradeMeta} className="space-y-3.5 p-5">
              {tradeMetaModalError && (
                <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{tradeMetaModalError}</span>
                </div>
              )}
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <div className="font-mono font-bold text-slate-900">
                  {tradeMetaTarget.part_number}
                </div>
                <div className="text-slate-600">
                  {getProductName(tradeMetaTarget)}
                </div>
                <div className="mt-1 text-[11px] text-slate-400">
                  단위(Unit):{" "}
                  <strong className="font-mono text-slate-600">
                    {tradeMetaTarget.unit}
                  </strong>{" "}
                  (Mock ERP 원본 — 수정 불가)
                </div>
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700">
                  HS 코드 *
                </label>
                <input
                  type="text"
                  required
                  value={metaHsCode}
                  onChange={(e) => setMetaHsCode(e.target.value)}
                  placeholder="예: 8413.60"
                  className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 font-mono text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700">
                  원산지 (Origin Country) *
                </label>
                <input
                  type="text"
                  required
                  value={metaOriginCountry}
                  onChange={(e) => setMetaOriginCountry(e.target.value)}
                  placeholder="예: Japan"
                  className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700">
                  무역 비고 (선택)
                </label>
                <textarea
                  rows={2}
                  value={metaNotes}
                  onChange={(e) => setMetaNotes(e.target.value)}
                  placeholder="통관/원산지 관련 참고 사항"
                  className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                />
              </div>
              <div className="text-[11px] text-slate-400">
                마지막 ERP 동기화:{" "}
                {formatTimestamp(
                  tradeMetaTarget.synced_at ?? tradeMetaTarget.erp_synced_at,
                )}
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={closeTradeMetaModal}
                  className="rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  취소
                </button>
                <button
                  type="submit"
                  disabled={metaSaving}
                  className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
                >
                  {metaSaving && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  저장
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
