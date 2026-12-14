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
// Documents & OCR Review (/api/v1/documents)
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
  unmatched_part_numbers?: string[];
  uploaded_by: number | null;
  reviewed_by: number | null;
  reviewed_at: string | null;
  created_at: string;
}

export interface DocumentDetailResponse extends DocumentListItem {
  raw_text: string | null;
  extracted_data: Record<string, unknown> | null;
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
// Trade Cases, Procurement, Quotations, POs & Invoices
// ---------------------------------------------------------------------------

export type FulfillmentSource = "PENDING" | "INVENTORY" | "PROCUREMENT";

export type SelectionMode = "SINGLE" | "SPLIT";

export type SupplierRfqStatus =
  | "DRAFT"
  | "SENT_CONFIRMED"
  | "QUOTED"
  | "OVERDUE"
  | "CANCELLED";

export type QuotationStatus =
  | "DRAFT"
  | "PENDING_APPROVAL"
  | "APPROVED"
  | "REJECTED"
  | "SUPERSEDED";

export type PoStatus =
  | "CREATED"
  | "ERP_SYNC_PENDING"
  | "ERP_SYNCED"
  | "ERP_SYNC_FAILED"
  | "CANCELLED";

export type InvoiceStatus = "ISSUED" | "VOID";

export type EmailDraftType =
  | "SUPPLIER_RFQ"
  | "SUPPLIER_REMINDER"
  | "CUSTOMER_QUOTATION_REPLY"
  | "CLARIFICATION_REQUEST";

export type ClarificationType =
  | "NEW_CUSTOMER"
  | "PRODUCT_MISMATCH"
  | "UNREGISTERED_PRICE_OR_SUPPLIER"
  | "ORIGIN_MISMATCH"
  | "INCOTERMS_SURCHARGE"
  | "OCR_UNCERTAIN"
  | "OTHER";

export type ClarificationStatus = "PENDING" | "RESOLVED" | "DISMISSED";

export type AgentRunStatus = "RUNNING" | "PAUSED" | "COMPLETED" | "FAILED";

export type AgentStopReason =
  | "NEEDS_CLARIFICATION"
  | "WAITING_SUPPLIER_QUOTES"
  | "QUOTATION_CREATED"
  | "MAX_STEPS_REACHED"
  | "COMPLETED"
  | "ERROR";

export interface CaseListItem {
  id: number;
  case_no: string;
  status: CaseStatus;
  previous_status: CaseStatus | null;
  customer_id: number | null;
  customer_name: string | null;
  incoterms: string;
  port_of_loading: string;
  port_of_discharge: string | null;
  requested_delivery_days: number | null;
  requires_manual_surcharge: boolean;
  surcharge_amount: string;
  surcharge_confirmed: boolean;
  selection_mode: SelectionMode;
  item_count: number;
  latest_quotation_no: string | null;
  latest_quotation_status: QuotationStatus | null;
  latest_grand_total: string | null;
  created_at: string;
  updated_at: string;
}

export interface CaseListResponse {
  items: CaseListItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface CreateCaseItemInput {
  line_no: number;
  raw_part_number?: string | null;
  raw_description: string;
  quantity: number;
  unit?: string;
}

export interface CreateCaseRequest {
  customer_id?: number | null;
  incoterms?: string;
  port_of_loading?: string;
  port_of_discharge?: string | null;
  requested_delivery_days?: number | null;
  requested_delivery_text?: string | null;
  items?: CreateCaseItemInput[];
}

export interface UpdateCaseRequest {
  customer_id?: number | null;
  incoterms?: string;
  port_of_loading?: string;
  port_of_discharge?: string | null;
  requested_delivery_days?: number | null;
  requested_delivery_text?: string | null;
  surcharge_amount?: string;
  surcharge_note?: string | null;
  surcharge_confirmed?: boolean;
}

export interface CaseItemDetail {
  id: number;
  case_item_id?: number;
  line_no: number;
  raw_part_number: string | null;
  raw_description?: string | null;
  raw_product_name?: string | null;
  product_cache_id: number | null;
  matched_part_number?: string | null;
  matched_product_name?: string | null;
  part_number?: string | null;
  product_name?: string | null;
  hs_code: string | null;
  origin_country: string | null;
  quantity: number;
  unit: string;
  erp_available_qty: number | null;
  fulfillment_source: FulfillmentSource;
  confirmed_unit_cost: string | null;
  selected_supplier_id?: number | null;
  selected_erp_supplier_id?: number | null;
  selected_supplier_quote_id?: number | null;
  selected_erp_supplier_code?: string | null;
  selected_supplier_name?: string | null;
  selected_quote_item_id?: number | null;
  is_uncertain?: boolean;
}

export interface CaseDocumentSummary {
  id?: number;
  document_id?: number;
  file_name?: string;
  original_filename?: string;
  document_type: DocumentType;
  extraction_method: ExtractionMethod | null;
  ocr_confidence: string | number | null;
  is_uncertain: boolean;
  review_status: ReviewStatus;
  injection_warning?: boolean;
  created_at: string;
}

export interface ClarificationItem {
  id: number;
  clarification_id?: number;
  case_id?: number;
  agent_run_id?: number | null;
  clarification_type: ClarificationType;
  target_case_item_id?: number | null;
  question_text: string;
  options_json?: Array<Record<string, unknown>>;
  status: ClarificationStatus;
  response_json?: Record<string, unknown> | null;
  resolved_by?: number | null;
  resolved_at?: string | null;
  created_at: string;
}

export interface InventoryCheckItem {
  case_item_id: number;
  line_no?: number;
  part_number: string | null;
  product_name?: string | null;
  requested_qty?: number;
  quantity?: number;
  available_qty?: number | null;
  erp_available_qty?: number | null;
  fulfillment_source: FulfillmentSource;
  avg_purchase_price?: string | null;
  confirmed_unit_cost?: string | null;
}

export interface InventoryCheckResponse {
  case_id: number;
  all_items_in_stock: boolean;
  inventory_item_count: number;
  procurement_item_count: number;
  items: InventoryCheckItem[];
}

export interface SrfqItem {
  id: number;
  srfq_id?: number;
  srfq_no: string;
  case_id: number;
  erp_supplier_id?: number;
  erp_supplier_code: string | null;
  supplier_name: string;
  supplier_email?: string | null;
  status: SupplierRfqStatus;
  due_date: string | null;
  items_snapshot_json?: Array<Record<string, unknown>>;
  email_subject?: string | null;
  email_body_draft?: string | null;
  reminder_draft?: string | null;
  sent_confirmed_by?: number | null;
  sent_confirmed_at?: string | null;
  created_at: string;
}

export interface CreateSupplierRfqsRequest {
  supplier_codes?: string[];
  due_date?: string | null;
  notes?: string | null;
}

export interface CreateSupplierRfqsResponse {
  case_id: number;
  case_status: CaseStatus;
  created_srfqs: SrfqItem[];
  email_draft_ids: number[];
}

export interface UpdateSupplierRfqRequest {
  status?: "SENT_CONFIRMED" | "OVERDUE" | "CANCELLED";
  due_date?: string | null;
}

export interface SupplierQuoteItemDetail {
  id?: number;
  supplier_quote_item_id?: number;
  quote_item_id?: number;
  case_item_id: number;
  part_number?: string | null;
  product_name?: string | null;
  quantity: number;
  unit_price: string;
  line_total: string;
  quoted_origin: string | null;
  master_origin?: string | null;
  origin_mismatch_flag: boolean;
  lead_time_days?: number | null;
  notes?: string | null;
}

export interface SupplierQuoteDetail {
  id?: number;
  supplier_quote_id?: number;
  case_id?: number;
  supplier_rfq_id?: number | null;
  document_id?: number | null;
  erp_supplier_id?: number;
  erp_supplier_code: string | null;
  supplier_name: string;
  currency?: string;
  total_amount?: string;
  total_cost?: string;
  lead_time_days: number | null;
  lead_time_text?: string | null;
  valid_until?: string | null;
  is_complete?: boolean;
  is_complete_quote?: boolean;
  comparison_rank?: number | null;
  rank?: number | null;
  is_recommended: boolean;
  is_selected: boolean;
  has_origin_mismatch?: boolean;
  origin_mismatches?: SupplierComparisonOriginMismatch[];
  received_at?: string;
  selected_at?: string | null;
  items: SupplierQuoteItemDetail[];
}

export interface SupplierComparisonOriginMismatch {
  part_number: string;
  master_origin: string | null;
  quoted_origin: string | null;
}

export interface SupplierComparisonQuoteItem {
  supplier_quote_item_id?: number;
  case_item_id?: number;
  quote_item_id?: number;
  part_number: string;
  quantity: number;
  unit_price: string;
  line_total: string;
  quoted_origin: string | null;
  master_origin?: string | null;
  origin_mismatch_flag: boolean;
}

export interface SupplierComparisonQuote {
  supplier_quote_id: number;
  erp_supplier_code: string | null;
  supplier_name: string;
  total_cost: string;
  lead_time_days: number | null;
  rank: number | null;
  is_recommended: boolean;
  is_selected?: boolean;
  is_complete?: boolean;
  is_complete_quote?: boolean;
  origin_mismatches: SupplierComparisonOriginMismatch[];
  items: SupplierComparisonQuoteItem[];
}

export interface SupplierComparisonResponse {
  case_id: number;
  comparison_rule: string;
  recommended_supplier_quote_id: number | null;
  recommended_erp_supplier_code: string | null;
  recommended_supplier_name: string | null;
  quotes: SupplierComparisonQuote[];
}

export interface SplitItemSelection {
  case_item_id: number;
  supplier_quote_item_id: number;
}

export interface SelectSupplierQuoteRequest {
  selection_mode: SelectionMode;
  supplier_quote_id?: number;
  item_selections?: SplitItemSelection[];
  selection_reason?: string;
}

export interface SelectSupplierQuoteResponse {
  case_id: number;
  selection_mode: SelectionMode;
  selected_erp_supplier_code?: string | null;
  selected_total_cost: string;
  purchase_price_recorded_to_erp?: boolean;
  ready_for_quotation?: boolean;
}

export interface QuotationItemResponse {
  id?: number;
  line_no?: number;
  case_item_id?: number;
  part_number: string;
  product_name: string;
  hs_code: string;
  origin_country: string;
  fulfillment_source: FulfillmentSource;
  quantity: number;
  unit?: string;
  unit_cost: string;
  markup_rate?: string;
  unit_sell_price: string;
  line_cost?: string;
  line_total?: string;
  line_sell?: string;
  origin_mismatch_flag?: boolean;
}

export interface QuotationResponse {
  id?: number;
  quotation_id?: number;
  quotation_no: string;
  case_id: number;
  version: number;
  status: QuotationStatus;
  currency: string;
  incoterms: string;
  port_of_loading: string;
  port_of_discharge: string | null;
  requires_manual_surcharge: boolean;
  surcharge_amount: string;
  surcharge_note: string | null;
  surcharge_confirmed: boolean;
  delivery_terms?: string | null;
  delivery_lead_time_days?: number | null;
  delivery_lead_time_text?: string | null;
  payment_terms: string;
  valid_until?: string | null;
  validity_days?: number | null;
  markup_rate?: string;
  applied_markup_rate?: string;
  total_cost: string;
  total_sell: string;
  grand_total: string;
  gross_profit: string;
  gross_margin_rate: string;
  min_gross_margin_rate?: string;
  min_gross_margin_threshold?: string;
  is_below_min_margin: boolean;
  required_approver_role?: UserRole;
  approved_by?: number | null;
  approved_at?: string | null;
  approval_comment?: string | null;
  created_at?: string;
  items: QuotationItemResponse[];
}

export interface CreateQuotationRequest {
  case_id: number;
  markup_rate?: string;
  incoterms?: string;
  port_of_loading?: string;
  port_of_discharge?: string | null;
  surcharge_amount?: string;
  surcharge_note?: string | null;
  surcharge_confirmed?: boolean;
  payment_terms?: string;
  validity_days?: number;
}

export interface UpdateQuotationRequest {
  markup_rate?: string;
  incoterms?: string;
  port_of_loading?: string;
  port_of_discharge?: string | null;
  surcharge_amount?: string;
  surcharge_note?: string | null;
  surcharge_confirmed?: boolean;
  payment_terms?: string;
  validity_days?: number;
}

export interface ApproveQuotationRequest {
  approval_comment?: string;
  generate_reply_email_draft: boolean;
}

export interface ApproveQuotationResponse {
  quotation_id: number;
  quotation_no: string;
  version: number;
  status: QuotationStatus;
  approved_by: number;
  approved_role: UserRole;
  approved_at: string;
  case_status: CaseStatus;
  reply_email_draft_id?: number | null;
}

export interface RejectQuotationRequest {
  reject_reason: string;
  cancel_case: boolean;
}

export interface PurchaseOrderItemResponse {
  id?: number;
  line_no?: number;
  part_number: string;
  product_name: string;
  quantity: number;
  unit?: string;
  unit_cost: string;
  line_total: string;
}

export interface PurchaseOrderResponse {
  id?: number;
  po_id?: number;
  po_no: string;
  case_id: number;
  quotation_id?: number;
  erp_supplier_id?: number;
  erp_supplier_code: string | null;
  supplier_name: string;
  currency: string;
  total_amount: string;
  idempotency_key: string;
  status: PoStatus;
  erp_po_id?: number | null;
  erp_po_no: string | null;
  erp_synced_at?: string | null;
  erp_error_message?: string | null;
  purchase_price_recorded_to_erp?: boolean;
  expected_delivery_date?: string | null;
  delivery_terms?: string | null;
  payment_terms?: string | null;
  notes?: string | null;
  excluded_inventory_item_count?: number;
  created_at?: string;
  items: PurchaseOrderItemResponse[];
}

export interface CreatePurchaseOrderRequest {
  case_id: number;
  expected_delivery_date?: string | null;
  notes?: string | null;
}

export interface CommercialInvoiceItem {
  line_no?: number;
  part_number: string;
  product_name?: string;
  hs_code: string;
  origin_country: string;
  quantity: number;
  unit?: string;
  unit_sell_price: string;
  line_total: string;
}

export interface CommercialInvoiceResponse {
  id?: number;
  invoice_id?: number;
  invoice_no: string;
  case_id: number;
  quotation_id: number;
  quotation_no?: string | null;
  currency: string;
  incoterms: string;
  port_of_loading: string;
  port_of_discharge: string;
  shipment_date: string;
  vessel_or_flight?: string | null;
  payment_terms: string;
  surcharge_amount: string;
  total_sell?: string;
  subtotal_amount?: string;
  grand_total?: string;
  total_amount?: string;
  status?: InvoiceStatus;
  case_status?: CaseStatus;
  issued_at?: string;
  created_at?: string;
  items?: CommercialInvoiceItem[];
  items_snapshot_json?: CommercialInvoiceItem[];
}

export interface CreateInvoiceRequest {
  case_id: number;
  shipment_date: string;
  vessel_or_flight?: string | null;
  payment_terms?: string;
}

export interface EmailDraftItem {
  id: number;
  email_draft_id?: number;
  case_id: number;
  draft_type: EmailDraftType;
  recipient_name: string | null;
  recipient_email: string | null;
  subject: string;
  body: string;
  created_by_agent_run_id?: number | null;
  created_by_user_id?: number | null;
  created_at: string;
}

export interface CreateEmailDraftRequest {
  draft_type: EmailDraftType;
  srfq_id?: number;
  quotation_id?: number;
  recipient_name?: string;
  recipient_email?: string;
}

export interface PendingClarificationSummary {
  id: number;
  case_id: number;
  agent_run_id: number | null;
  clarification_type: ClarificationType;
  target_case_item_id: number | null;
  question_text: string;
  options_json: Array<Record<string, unknown>>;
  status: ClarificationStatus;
  response_json: Record<string, unknown> | null;
  created_at: string;
}

export interface ClarificationAnswerRequest {
  resolution_type?: string | null;
  answer_payload?: Record<string, unknown>;
  selected_product_id?: number | null;
  product_cache_id?: number | null;
  selected_part_number?: string | null;
  supplier_codes?: string[] | null;
  selected_supplier_codes?: string[] | null;
  note?: string | null;
  confirm?: boolean | null;
  comment?: string | null;
  auto_resume_agent?: boolean;
}

export interface ClarificationAnswerResponse {
  clarification_id: number;
  status: ClarificationStatus;
  resolved_by: number;
  restored_status: CaseStatus | null;
  case_status: CaseStatus;
  resumed_agent_run_id?: number | null;
}

export interface AgentToolCallSummary {
  id?: number;
  step_no: number;
  tool_name: string;
  input_args_json?: Record<string, unknown>;
  output_result_json?: Record<string, unknown> | null;
  status: "SUCCESS" | "FAILED" | "BLOCKED";
  error_message?: string | null;
  duration_ms: number | null;
  created_at?: string;
}

export interface AgentRunSummary {
  id: number;
  agent_run_id?: number;
  resumed_from_run_id: number | null;
  case_id: number | null;
  trigger_source?: string;
  user_prompt?: string | null;
  run_status: AgentRunStatus;
  stop_reason: AgentStopReason | null;
  case_status_before?: CaseStatus | string | null;
  case_status_after?: CaseStatus | string | null;
  start_case_status?: CaseStatus | string | null;
  end_case_status?: CaseStatus | string | null;
  assistant_summary?: string | null;
  summary_message?: string | null;
  error_message?: string | null;
  step_count?: number;
  llm_model?: string | null;
  total_tokens?: number | null;
  started_at: string;
  finished_at: string | null;
  pending_clarification?: PendingClarificationSummary | null;
  tool_calls?: AgentToolCallSummary[];
}

export interface AgentRunResponse {
  id: number;
  agent_run_id: number;
  resumed_from_run_id: number | null;
  case_id: number | null;
  trigger_source: string;
  user_prompt: string | null;
  run_status: AgentRunStatus;
  stop_reason: AgentStopReason | null;
  case_status_before: CaseStatus | string | null;
  case_status_after: CaseStatus | string | null;
  start_case_status: CaseStatus | string | null;
  end_case_status: CaseStatus | string | null;
  assistant_summary: string | null;
  summary_message: string | null;
  error_message: string | null;
  step_count: number;
  llm_model: string | null;
  total_tokens: number | null;
  started_at: string;
  finished_at: string | null;
  pending_clarification: PendingClarificationSummary | null;
  tool_calls: AgentToolCallSummary[];
}

export interface AgentRunListResponse {
  items: AgentRunResponse[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export type AgentTriggerSource =
  | "USER_CHAT"
  | "DOCUMENT_UPLOAD"
  | "CLARIFICATION_RESUME"
  | "SUPPLIER_QUOTE_UPLOAD"
  | "FOLDER_AUTOMATION";

export type AgentResumeTriggerSource =
  | "CLARIFICATION_RESUME"
  | "SUPPLIER_QUOTE_UPLOAD"
  | "USER_CHAT";

export interface CreateAgentRunRequest {
  case_id?: number;
  user_prompt?: string;
  trigger_source?: AgentTriggerSource;
}

export interface ResumeAgentRunRequest {
  user_prompt?: string;
  trigger_source?: AgentResumeTriggerSource;
}


export interface CaseDetailResponse {
  id: number;
  case_no: string;
  status: CaseStatus;
  previous_status: CaseStatus | null;
  customer_id: number | null;
  customer_name: string | null;
  customer_country: string | null;
  customer_payment_terms: string | null;
  incoterms: string;
  port_of_loading: string;
  port_of_discharge: string | null;
  requested_delivery_days: number | null;
  requested_delivery_text: string | null;
  requires_manual_surcharge: boolean;
  surcharge_amount: string;
  surcharge_note: string | null;
  surcharge_confirmed: boolean;
  selection_mode: SelectionMode;
  cancel_reason: string | null;
  cancelled_at: string | null;
  created_at: string;
  updated_at: string;
  items: CaseItemDetail[];
  documents: CaseDocumentSummary[];
  clarifications: ClarificationItem[];
  supplier_rfqs: SrfqItem[];
  supplier_quotes: SupplierQuoteDetail[];
  quotations: QuotationResponse[];
  purchase_orders: PurchaseOrderResponse[];
  invoices: CommercialInvoiceResponse[];
  email_drafts: EmailDraftItem[];
  agent_runs: AgentRunSummary[];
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

// ---------------------------------------------------------------------------
// Knowledge Base & RAG Search (/api/v1/knowledge)
// ---------------------------------------------------------------------------

export type KnowledgeCategory =
  | "SALES_POLICY"
  | "QUOTATION_GUIDE"
  | "PRODUCT_CATALOG"
  | "CUSTOMER_GUIDE"
  | "TRADE_MANUAL"
  | "OTHER";

export type KnowledgeIndexStatus = "PENDING" | "INDEXED" | "FAILED";

export interface KnowledgeDocumentItem {
  id: number;
  knowledge_doc_id: number;
  title: string;
  category: KnowledgeCategory;
  original_filename: string;
  file_sha256: string;
  page_count: number | null;
  chunk_count: number;
  index_status: KnowledgeIndexStatus;
  error_message: string | null;
  uploaded_by: number | null;
  created_at: string;
  updated_at: string;
}

export interface KnowledgeDocumentListResponse {
  items: KnowledgeDocumentItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface KnowledgeDeleteResponse {
  deleted: boolean;
  knowledge_doc_id: number;
}

export interface KnowledgeCitation {
  knowledge_doc_id: number;
  document_title: string;
  document_name: string;
  category: KnowledgeCategory;
  page_number: number;
  chunk_index: number;
  similarity_score: number;
  excerpt: string;
}

export interface KnowledgeQueryRequest {
  question: string;
  top_k?: number;
  category?: KnowledgeCategory;
}

export interface KnowledgeQueryResponse {
  question: string;
  answer: string;
  has_sufficient_evidence: boolean;
  citations: KnowledgeCitation[];
  applied_threshold: number;
  top_similarity: number | null;
  closest_document_title?: string | null;
  closest_document_name?: string | null;
}

// ---------------------------------------------------------------------------
// Analytics & Dashboard (/api/v1/analytics)
// ---------------------------------------------------------------------------

export interface AnalyticsActivityItem {
  case_id: number;
  case_no: string;
  title: string;
  customer_name: string | null;
  case_status: CaseStatus;
  updated_at: string;
}

export interface AnalyticsSummaryResponse {
  period: string;
  new_rfq_count: number;
  pending_approval_count: number;
  needs_clarification_count: number;
  waiting_supplier_quotes_count: number;
  auto_processed_count: number;
  ordered_or_invoiced_amount: string;
  quoted_total_amount: string;
  win_rate_percent: string;
  avg_gross_margin_rate: string;
  recent_activities: AnalyticsActivityItem[];
  action_required_cases: AnalyticsActivityItem[];
}

export interface MonthlyTrendItem {
  month: string; // "YYYY-MM"
  quoted_count: number;
  quoted_amount: string;
  ordered_count: number;
  ordered_amount: string;
  cancelled_count: number;
  win_rate_percent: string;
}

export interface MonthlyTrendsResponse {
  months: number;
  items: MonthlyTrendItem[];
}

export interface ClarificationBreakdownItem {
  clarification_type: ClarificationType | string;
  count: number;
}

export interface ToolPerformanceStat {
  tool_name: string;
  total_calls: number;
  success_calls: number;
  failed_calls: number;
  blocked_calls: number;
  success_rate_percent: string;
  avg_duration_ms: number | null;
}

export interface AgentPerformanceResponse {
  total_runs: number;
  completed_runs: number;
  paused_runs: number;
  failed_runs: number;
  avg_steps_per_run: string | number;
  clarification_breakdown: ClarificationBreakdownItem[];
  tool_stats: ToolPerformanceStat[];
}

// ---------------------------------------------------------------------------
// Automation Inbox & RPA Jobs (/api/v1/automation)
// ---------------------------------------------------------------------------

export type AutomationInboxType = "CUSTOMER_RFQ" | "SUPPLIER_QUOTE";

export type AutomationJobType =
  | "WATCH_CUSTOMER_RFQ"
  | "WATCH_SUPPLIER_QUOTE"
  | "ERP_SCHEDULED_SYNC"
  | "PLAYWRIGHT_ERP_CHECK"
  | "CUSTOMER_RFQ"
  | "SUPPLIER_QUOTE";

export type AutomationJobStatus =
  | "QUEUED"
  | "RUNNING"
  | "SUCCEEDED"
  | "SKIPPED_DUPLICATE"
  | "FAILED";

export interface AutomationDropResponse {
  job_id: number;
  job_type: AutomationJobType | string;
  file_name: string;
  file_hash_sha256: string;
  status: AutomationJobStatus;
  document_id: number | null;
  case_id: number | null;
  case_no: string | null;
  existing_document_id: number | null;
  existing_case_id: number | null;
  agent_run_id: number | null;
  message: string;
}

export interface AutomationScanInboxResponse {
  scanned_dir: string;
  scanned_files: number;
  succeeded_count: number;
  skipped_duplicate_count: number;
  failed_count: number;
  jobs: AutomationDropResponse[];
}

export interface AutomationJobItem {
  id?: number;
  job_id?: number;
  job_type: AutomationJobType | string;
  file_name?: string | null;
  watched_file_path?: string | null;
  file_hash_sha256?: string | null;
  file_sha256?: string | null;
  status: AutomationJobStatus;
  document_id: number | null;
  case_id: number | null;
  case_no?: string | null;
  attempt_count?: number;
  result_summary?: string | null;
  result_summary_json?: Record<string, unknown> | null;
  error_message?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  created_at: string;
}

export interface AutomationJobListResponse {
  items: AutomationJobItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

// ---------------------------------------------------------------------------
// ERP Fault Simulation & Sync Retry (/api/v1/erp, /api/v1/purchase-orders)
// ---------------------------------------------------------------------------

export interface ErpFaultRuleItem {
  target_endpoint: string;
  remaining_failures: number;
  status_code: number;
  delay_seconds?: number;
}

export interface ErpFaultSimulationStatus {
  simulation_enabled: boolean;
  rules: ErpFaultRuleItem[];
}

export interface ErpFaultSimulationRequest {
  target_endpoint: string;
  fail_next_n: number;
  status_code: 500 | 502 | 503 | 504;
  delay_seconds?: number;
}

export interface ErpSyncLogRetryResponse {
  retried_log_id: number;
  new_log_id: number | null;
  sync_type: ErpSyncType | string;
  status: ErpSyncStatus | string;
  idempotency_key: string | null;
  retry_count: number;
  erp_po_no: string | null;
  idempotent_replay: boolean;
  message: string;
}

export interface PurchaseOrderSyncErpResponse extends PurchaseOrderResponse {
  idempotent_replay?: boolean;
  retry_count?: number;
  sync_log_id?: number | null;
}


