export type UserRole = "STAFF" | "MANAGER";

export type CaseStatus =
  | "RECEIVED"
  | "NEEDS_CLARIFICATION"
  | "WAITING_SUPPLIER_QUOTES"
  | "QUOTATION_PENDING_APPROVAL"
  | "APPROVED"
  | "ORDERED"
  | "INVOICED"
  | "CANCELLED";

export type CustomerStatus = "DRAFT" | "ACTIVE" | "INACTIVE";

export type ErpSyncType =
  | "PRODUCTS_SYNC"
  | "SUPPLIERS_SYNC"
  | "INVENTORY_CHECK"
  | "PO_REGISTER"
  | "PRICE_HISTORY_UPDATE";

export type ErpSyncStatus = "SUCCESS" | "FAILED" | "RETRYING";

export interface User {
  id: number;
  user_id?: number;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  last_login_at?: string | null;
  created_at?: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in?: number;
  user: User;
}

export interface ApiErrorDetail {
  code: string;
  message: string;
  details?: Record<string, unknown>;
  request_id?: string;
}

export interface ApiErrorResponse {
  error?: ApiErrorDetail;
  code?: string;
  message?: string;
  details?: Record<string, unknown>;
  request_id?: string;
  detail?: string | ApiErrorDetail | Array<{ msg?: string; loc?: unknown[] }>;
}

export interface HealthResponse {
  status: string;
  service?: string;
  database?: string;
  erp?: string | { status?: string; latency_ms?: number };
  erp_status?: string;
  mock_erp?: string | { status?: string; latency_ms?: number };
  dependencies?: Record<string, unknown>;
}

export interface CreateUserRequest {
  email: string;
  password: string;
  full_name: string;
  role: UserRole;
}

export interface UpdateUserRequest {
  full_name?: string;
  role?: UserRole;
  is_active?: boolean;
}

export interface UserListResponse {
  items: User[];
  total: number;
  page?: number;
  page_size?: number;
  total_pages?: number;
}

// ---------------------------------------------------------------------------
// Master Data — Customers (SoT: TradeFlow AI DB)
// ---------------------------------------------------------------------------

export interface Customer {
  id: number;
  customer_id?: number;
  company_name: string;
  country?: string | null;
  contact_name?: string | null;
  contact_email?: string | null;
  phone?: string | null;
  default_incoterms: string;
  default_payment_terms: string;
  status: CustomerStatus;
  is_new_customer?: boolean;
  approved_by?: number | null;
  approved_role?: UserRole | null;
  approved_at?: string | null;
  notes?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface CustomerCaseSummary {
  id: number;
  case_no: string;
  status: CaseStatus;
  incoterms?: string;
  created_at?: string;
}

export interface CustomerDetail extends Customer {
  rfq_case_count?: number;
  case_count?: number;
  recent_cases?: CustomerCaseSummary[];
}

export interface CustomerListResponse {
  items: Customer[];
  total: number;
  page?: number;
  page_size?: number;
  total_pages?: number;
}

export interface CreateCustomerRequest {
  company_name: string;
  country?: string | null;
  contact_name?: string | null;
  contact_email?: string | null;
  phone?: string | null;
  default_incoterms?: string;
  default_payment_terms?: string;
  status?: CustomerStatus;
  notes?: string | null;
}

export interface UpdateCustomerRequest {
  company_name?: string;
  country?: string | null;
  contact_name?: string | null;
  contact_email?: string | null;
  phone?: string | null;
  default_incoterms?: string;
  default_payment_terms?: string;
  status?: CustomerStatus;
  notes?: string | null;
}

export interface ApproveCustomerRequest {
  default_payment_terms?: string;
  notes?: string | null;
}

// ---------------------------------------------------------------------------
// Master Data — Products, Trade Meta, Inventory & Suppliers
// ---------------------------------------------------------------------------

export interface RealtimeInventory {
  product_id?: number;
  part_number?: string;
  on_hand_qty: number;
  reserved_qty: number;
  available_qty: number;
  avg_purchase_price: string | null;
  updated_at?: string | null;
}

export interface RegisteredSupplier {
  id?: number;
  supplier_id?: number;
  erp_supplier_id?: number;
  supplier_code?: string;
  erp_supplier_code?: string;
  supplier_name: string;
  country?: string | null;
  contact_email?: string | null;
  lead_time_days?: number | null;
  default_lead_time_days?: number | null;
  last_purchase_price?: string | null;
  last_quoted_price?: string | null;
  is_preferred?: boolean | null;
}

export interface ProductItem {
  id: number;
  product_id?: number;
  erp_product_id?: number;
  part_number: string;
  product_name?: string;
  name?: string;
  category?: string | null;
  specification?: string | null;
  spec?: string | null;
  manufacturer?: string | null;
  unit: string;
  is_active?: boolean;
  hs_code?: string | null;
  origin_country?: string | null;
  trade_meta_notes?: string | null;
  notes?: string | null;
  suppliers_count?: number;
  registered_supplier_count?: number;
  suppliers_json?: RegisteredSupplier[];
  similarity_score?: number | null;
  synced_at?: string | null;
  erp_synced_at?: string | null;
  updated_at?: string | null;
}

export interface ProductDetail extends ProductItem {
  erp_available?: boolean;
  realtime_inventory?: RealtimeInventory | null;
  registered_suppliers?: RegisteredSupplier[];
}

export interface ProductListResponse {
  items: ProductItem[];
  total: number;
  page?: number;
  page_size?: number;
  total_pages?: number;
}

export interface UpdateProductTradeMetaRequest {
  hs_code: string;
  origin_country: string;
  notes?: string | null;
}

export interface ErpSupplierItem {
  id: number;
  supplier_code?: string;
  erp_supplier_code?: string;
  supplier_name: string;
  country?: string | null;
  contact_email?: string | null;
  default_lead_time_days: number;
  is_active: boolean;
  lead_time_days?: number | null;
  last_quoted_price?: string | null;
  last_purchase_price?: string | null;
  is_preferred?: boolean | null;
  product_count?: number;
}

export interface ErpSupplierListResponse {
  items: ErpSupplierItem[];
  total: number;
}

export interface ErpPurchasePriceItem {
  id: number;
  product_id: number;
  part_number: string;
  supplier_id: number;
  supplier_code?: string;
  erp_supplier_code?: string;
  supplier_name: string;
  unit_price: string;
  currency: string;
  effective_date: string;
  source_po_id?: number | null;
  created_at?: string;
}

export interface ErpPurchasePriceListResponse {
  items: ErpPurchasePriceItem[];
  total: number;
}

// ---------------------------------------------------------------------------
// System — ERP Health, Sync, Logs & Settings
// ---------------------------------------------------------------------------

export interface ErpHealthDetail {
  status: string;
  service?: string;
  database?: string;
  erp_base_url?: string;
  latency_ms?: number | null;
  checked_at?: string;
  details?: Record<string, unknown>;
  error?: string | null;
  message?: string | null;
}

export interface ErpSyncMasterResponse {
  status?: string;
  products_synced?: number;
  products_created?: number;
  products_updated?: number;
  synced_products?: number;
  suppliers_checked?: number;
  suppliers_synced?: number;
  synced_suppliers?: number;
  synced_count?: number;
  created_count?: number;
  updated_count?: number;
  duration_ms?: number | null;
  synced_at?: string;
  sync_log_id?: number;
  sync_log_ids?: number[];
  message?: string;
}

export interface ErpSyncLogItem {
  id: number;
  sync_type: ErpSyncType;
  direction: "PULL" | "PUSH";
  entity_type?: string | null;
  entity_id?: number | null;
  idempotency_key?: string | null;
  http_status?: number | null;
  status: ErpSyncStatus;
  retry_count: number;
  attempt_count?: number;
  error_message?: string | null;
  duration_ms?: number | null;
  triggered_by?: number | null;
  created_at: string;
}

export interface ErpSyncLogListResponse {
  items: ErpSyncLogItem[];
  total: number;
  page?: number;
  page_size?: number;
  total_pages?: number;
}

export interface SystemSettings {
  default_markup_rate: string | number;
  min_gross_margin_rate: string | number;
  quotation_validity_days: number;
  inspection_shipping_buffer_days: number;
  supplier_quote_due_days: number;
  ocr_confidence_threshold: string | number;
  rag_similarity_threshold: string | number;
  rag_top_k: number;
  agent_max_steps: number;
  new_customer_default_payment_terms: string;
  supplier_comparison_policy: string;
  gemini_model: string;
  updated_at?: string | null;
}

// ---------------------------------------------------------------------------
// Documents & OCR Review (STEP 4 — /api/v1/documents)
// ---------------------------------------------------------------------------

export type DocumentType = "CUSTOMER_RFQ" | "SUPPLIER_QUOTE" | "KNOWLEDGE_DOC";

export type UploadDocumentType = "CUSTOMER_RFQ" | "SUPPLIER_QUOTE";

export type ExtractionMethod =
  | "PYMUPDF"
  | "TESSERACT_OCR"
  | "OPENPYXL"
  | "PLAIN_TEXT";

export type ReviewStatus = "PENDING_REVIEW" | "CONFIRMED";

export interface UncertainField {
  field: string;
  reason: string;
}

export interface CustomerRfqItemExtracted {
  line_no: number;
  extracted_part_number: string | null;
  raw_description: string;
  quantity: number;
  unit: string;
}

export interface CustomerRfqExtracted {
  customer_name?: string | null;
  contact_email?: string | null;
  incoterms?: string | null;
  port_of_discharge?: string | null;
  requested_delivery_text?: string | null;
  requested_delivery_days?: number | null;
  requires_manual_surcharge?: boolean;
  items: CustomerRfqItemExtracted[];
}

export interface SupplierQuoteItemExtracted {
  line_no: number;
  extracted_part_number: string | null;
  raw_description: string;
  quantity: number;
  unit_price: string | number | null;
  quoted_origin?: string | null;
  lead_time_days?: number | null;
}

export interface SupplierQuoteExtracted {
  supplier_name?: string | null;
  erp_supplier_code?: string | null;
  currency?: string | null;
  lead_time_days?: number | null;
  valid_until?: string | null;
  items: SupplierQuoteItemExtracted[];
}

export interface DocumentListItem {
  document_id: number;
  file_name: string;
  mime_type: string;
  file_size_bytes: number;
  file_hash_sha256: string;
  document_type: DocumentType;
  extraction_method: ExtractionMethod | null;
  ocr_confidence: string | number | null;
  is_uncertain: boolean;
  review_status: ReviewStatus;
  case_id: number | null;
  case_no: string | null;
  injection_warning: boolean;
  missing_fields: string[];
  uncertain_fields: UncertainField[];
  uploaded_by: number | null;
  reviewed_by: number | null;
  reviewed_at: string | null;
  created_at: string;
}

export interface DocumentDetailResponse extends DocumentListItem {
  raw_text: string | null;
  extracted_data: Record<string, unknown> | null;
  unmatched_part_numbers?: string[];
}

export interface DocumentUploadResponse {
  document_id: number;
  file_name: string;
  file_hash_sha256: string;
  document_type: DocumentType;
  extraction_method: ExtractionMethod | null;
  ocr_confidence: string | number | null;
  is_uncertain: boolean;
  review_status: ReviewStatus;
  case_id: number | null;
  case_no: string | null;
  extracted_data: Record<string, unknown> | null;
  uncertain_fields: UncertainField[];
  missing_fields: string[];
  unmatched_part_numbers?: string[];
  injection_warning: boolean;
  created_at: string;
}

export interface DocumentListResponse {
  items: DocumentListItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface DocumentReviewRequest {
  confirmed_data: Record<string, unknown>;
  review_notes?: string;
  erp_supplier_code?: string;
}

export interface DocumentReviewResponse {
  document_id: number;
  review_status: ReviewStatus;
  case_id: number | null;
  case_no: string | null;
  case_status: CaseStatus | null;
  reviewed_by: number | null;
  reviewed_at: string | null;
}

// ---------------------------------------------------------------------------
// Case Status Constants
// ---------------------------------------------------------------------------

export const CASE_STATUS_ORDER: CaseStatus[] = [
  "RECEIVED",
  "NEEDS_CLARIFICATION",
  "WAITING_SUPPLIER_QUOTES",
  "QUOTATION_PENDING_APPROVAL",
  "APPROVED",
  "ORDERED",
  "INVOICED",
  "CANCELLED",
];

export const CASE_STATUS_META: Record<
  CaseStatus,
  { labelKo: string; labelEn: string; badgeClass: string; dotClass: string }
> = {
  RECEIVED: {
    labelKo: "접수",
    labelEn: "Received",
    badgeClass: "bg-slate-100 text-slate-700 border-slate-200",
    dotClass: "bg-slate-500",
  },
  NEEDS_CLARIFICATION: {
    labelKo: "확인 필요",
    labelEn: "Needs Clarification",
    badgeClass: "bg-amber-50 text-amber-800 border-amber-200",
    dotClass: "bg-amber-500",
  },
  WAITING_SUPPLIER_QUOTES: {
    labelKo: "공급업체 회신 대기",
    labelEn: "Waiting Supplier Quotes",
    badgeClass: "bg-sky-50 text-sky-800 border-sky-200",
    dotClass: "bg-sky-500",
  },
  QUOTATION_PENDING_APPROVAL: {
    labelKo: "견적 승인 대기",
    labelEn: "Pending Approval",
    badgeClass: "bg-violet-50 text-violet-800 border-violet-200",
    dotClass: "bg-violet-500",
  },
  APPROVED: {
    labelKo: "견적 승인",
    labelEn: "Approved",
    badgeClass: "bg-indigo-50 text-indigo-800 border-indigo-200",
    dotClass: "bg-indigo-500",
  },
  ORDERED: {
    labelKo: "수주 확정",
    labelEn: "Ordered",
    badgeClass: "bg-teal-50 text-teal-800 border-teal-200",
    dotClass: "bg-teal-500",
  },
  INVOICED: {
    labelKo: "완료",
    labelEn: "Invoiced",
    badgeClass: "bg-emerald-50 text-emerald-800 border-emerald-200",
    dotClass: "bg-emerald-500",
  },
  CANCELLED: {
    labelKo: "종료",
    labelEn: "Cancelled",
    badgeClass: "bg-zinc-100 text-zinc-600 border-zinc-200",
    dotClass: "bg-zinc-400",
  },
};
