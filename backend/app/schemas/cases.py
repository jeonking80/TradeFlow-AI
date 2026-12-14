"""Pydantic v2 schemas for RFQ cases, inventory checks, SRFQs, supplier quotes, and email drafts."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.agent import AgentToolCallResponse
from app.schemas.invoices import InvoiceResponse
from app.schemas.purchase_orders import PurchaseOrderResponse
from app.schemas.quotations import QuotationResponse

SrfqStatusPatch = Literal["SENT_CONFIRMED", "OVERDUE", "CANCELLED"]
SelectionModeLiteral = Literal["SINGLE", "SPLIT"]
EmailDraftTypeLiteral = Literal[
    "SUPPLIER_RFQ",
    "SUPPLIER_REMINDER",
    "CUSTOMER_QUOTATION_REPLY",
    "CLARIFICATION_REQUEST",
]


class CaseItemCreateInput(BaseModel):
    line_no: int | None = Field(default=None, ge=1)
    raw_part_number: str | None = Field(default=None, max_length=100)
    raw_description: str | None = Field(default=None, max_length=255)
    product_cache_id: int | None = Field(default=None, ge=1)
    quantity: int = Field(ge=1)
    unit: str = Field(default="EA", min_length=1, max_length=20)


class CaseCreateRequest(BaseModel):
    customer_id: int | None = Field(default=None, ge=1)
    customer_name: str | None = Field(default=None, max_length=200)
    incoterms: str = Field(default="FOB Busan", min_length=2, max_length=50)
    port_of_loading: str = Field(
        default="Busan, Republic of Korea",
        min_length=2,
        max_length=100,
    )
    port_of_discharge: str | None = Field(default=None, max_length=100)
    requested_delivery_days: int | None = Field(default=None, ge=1)
    requested_delivery_text: str | None = Field(default=None, max_length=200)
    surcharge_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    surcharge_note: str | None = Field(default=None, max_length=500)
    surcharge_confirmed: bool = False
    items: list[CaseItemCreateInput] = Field(min_length=1)


class CaseUpdateRequest(BaseModel):
    customer_id: int | None = Field(default=None, ge=1)
    incoterms: str | None = Field(default=None, min_length=2, max_length=50)
    port_of_loading: str | None = Field(default=None, min_length=2, max_length=100)
    port_of_discharge: str | None = Field(default=None, max_length=100)
    requested_delivery_days: int | None = Field(default=None, ge=1)
    requested_delivery_text: str | None = Field(default=None, max_length=200)
    surcharge_amount: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    surcharge_note: str | None = Field(default=None, max_length=500)
    surcharge_confirmed: bool | None = None


class CaseListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_no: str
    status: str
    previous_status: str | None
    customer_id: int | None
    customer_name: str | None
    incoterms: str
    port_of_loading: str
    port_of_discharge: str | None
    requested_delivery_days: int | None
    requires_manual_surcharge: bool
    surcharge_amount: str
    surcharge_confirmed: bool
    selection_mode: str
    item_count: int
    latest_quotation_no: str | None
    latest_quotation_status: str | None
    latest_grand_total: str | None
    created_at: datetime
    updated_at: datetime


class CaseListResponse(BaseModel):
    items: list[CaseListItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class CaseItemResponse(BaseModel):
    id: int
    line_no: int
    raw_part_number: str | None
    raw_description: str
    quantity: int
    unit: str
    product_cache_id: int | None
    matched_part_number: str | None
    matched_product_name: str | None
    hs_code: str | None
    origin_country: str | None
    fulfillment_source: str
    erp_available_qty: int | None
    confirmed_unit_cost: str | None
    selected_supplier_quote_id: int | None
    selected_erp_supplier_id: int | None
    selected_erp_supplier_code: str | None
    selected_supplier_name: str | None


class CaseDocumentSummary(BaseModel):
    id: int
    document_type: str
    original_filename: str
    extraction_method: str | None
    ocr_confidence: str | None
    is_uncertain: bool
    review_status: str
    injection_warning: bool
    created_at: datetime


class CaseClarificationSummary(BaseModel):
    id: int
    case_id: int
    clarification_type: str
    target_case_item_id: int | None
    question_text: str
    options_json: list[dict[str, Any]]
    status: str
    response_json: dict[str, Any] | None
    resolved_by: int | None
    resolved_at: datetime | None
    created_at: datetime


class CaseAgentRunSummary(BaseModel):
    id: int
    case_id: int | None
    resumed_from_run_id: int | None
    trigger_source: str
    run_status: str
    stop_reason: str | None
    start_case_status: str | None = None
    end_case_status: str | None = None
    summary_message: str | None
    error_message: str | None = None
    step_count: int
    llm_model: str | None = None
    total_tokens: int = 0
    started_at: datetime
    finished_at: datetime | None
    tool_calls: list[AgentToolCallResponse] = Field(default_factory=list)


class SrfqItem(BaseModel):
    id: int
    srfq_no: str
    case_id: int
    erp_supplier_id: int
    erp_supplier_code: str | None
    supplier_name: str
    status: str
    due_date: date | None
    sent_confirmed_by: int | None
    sent_confirmed_at: datetime | None
    created_at: datetime


class SrfqCreateRequest(BaseModel):
    supplier_codes: list[str] | None = None
    due_date: date | None = None
    notes: str | None = Field(default=None, max_length=1000)


class SrfqCreateResponse(BaseModel):
    case_id: int
    case_status: str
    created_srfqs: list[SrfqItem]
    email_draft_ids: list[int]


class SrfqUpdateRequest(BaseModel):
    status: SrfqStatusPatch | None = None
    due_date: date | None = None


class SrfqUpdateResponse(SrfqItem):
    srfq_id: int
    reminder_email_draft_id: int | None = None


class OriginMismatchEntry(BaseModel):
    part_number: str
    master_origin: str
    quoted_origin: str


class SupplierQuoteCompareItemResponse(BaseModel):
    supplier_quote_item_id: int
    case_item_id: int
    part_number: str
    quantity: int
    unit_price: str
    line_total: str
    quoted_origin: str | None
    origin_mismatch_flag: bool


class SupplierQuoteCompareEntryResponse(BaseModel):
    supplier_quote_id: int
    erp_supplier_id: int
    erp_supplier_code: str | None
    supplier_name: str
    is_complete: bool
    is_selected: bool
    total_cost: str
    lead_time_days: int | None
    rank: int | None
    is_recommended: bool
    origin_mismatches: list[OriginMismatchEntry]
    items: list[SupplierQuoteCompareItemResponse]


class SupplierQuoteCompareResponse(BaseModel):
    case_id: int
    comparison_rule: str
    recommended_supplier_quote_id: int | None
    recommended_erp_supplier_code: str | None
    recommended_supplier_name: str | None
    quotes: list[SupplierQuoteCompareEntryResponse]


class SupplierQuoteListResponse(BaseModel):
    case_id: int
    items: list[SupplierQuoteCompareEntryResponse]
    total: int


class SplitItemSelectionInput(BaseModel):
    case_item_id: int = Field(ge=1)
    supplier_quote_item_id: int = Field(ge=1)


class SupplierQuoteSelectRequest(BaseModel):
    selection_mode: SelectionModeLiteral = "SINGLE"
    supplier_quote_id: int | None = Field(default=None, ge=1)
    item_selections: list[SplitItemSelectionInput] | None = None
    selection_reason: str | None = Field(default=None, max_length=1000)


class SupplierQuoteSelectResponse(BaseModel):
    case_id: int
    selection_mode: str
    selected_erp_supplier_code: str | None
    selected_total_cost: str
    purchase_price_recorded_to_erp: bool
    ready_for_quotation: bool


class InventoryCheckItemResponse(BaseModel):
    case_item_id: int
    line_no: int
    part_number: str
    requested_qty: int
    available_qty: int
    avg_purchase_price: str | None
    fulfillment_source: str
    confirmed_unit_cost: str | None


class InventoryCheckResponse(BaseModel):
    case_id: int
    all_items_in_stock: bool
    inventory_item_count: int
    procurement_item_count: int
    items: list[InventoryCheckItemResponse]


class ClarificationAnswerRequest(BaseModel):
    resolution_type: str | None = Field(default=None, max_length=64)
    answer_payload: dict[str, Any] = Field(default_factory=dict)
    selected_product_id: int | None = Field(default=None, ge=1)
    product_cache_id: int | None = Field(default=None, ge=1)
    selected_part_number: str | None = Field(default=None, max_length=100)
    part_number: str | None = Field(default=None, max_length=100)
    supplier_codes: list[str] | None = None
    selected_supplier_codes: list[str] | None = None
    note: str | None = Field(default=None, max_length=1000)
    confirm: bool | None = None
    confirmed: bool | None = None
    comment: str | None = Field(default=None, max_length=1000)
    auto_resume_agent: bool = False


class ClarificationAnswerResponse(BaseModel):
    clarification_id: int
    status: str
    resolved_by: int
    restored_status: str | None
    case_status: str
    resumed_agent_run_id: int | None = None


class ConfirmOrderResponse(BaseModel):
    case_id: int
    case_no: str
    status: str
    ordered_by: int
    ordered_at: datetime
    has_procurement_items: bool


class CancelCaseRequest(BaseModel):
    cancel_reason: str = Field(min_length=1, max_length=1000)

    @field_validator("cancel_reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("cancel_reason must not be blank.")
        return cleaned


class CancelCaseResponse(BaseModel):
    case_id: int
    case_no: str
    status: str
    cancel_reason: str
    cancelled_by: int
    cancelled_at: datetime


class EmailDraftCreateRequest(BaseModel):
    draft_type: EmailDraftTypeLiteral
    srfq_id: int | None = Field(default=None, ge=1)
    quotation_id: int | None = Field(default=None, ge=1)
    recipient_name: str | None = Field(default=None, max_length=200)
    recipient_email: str | None = Field(default=None, max_length=255)


class EmailDraftResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_id: int
    draft_type: str
    recipient_name: str | None
    recipient_email: str | None
    subject: str
    body: str
    created_by_agent_run_id: int | None
    created_by_user_id: int | None
    created_at: datetime


class EmailDraftListResponse(BaseModel):
    items: list[EmailDraftResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class CaseDetailResponse(BaseModel):
    id: int
    case_no: str
    status: str
    previous_status: str | None
    customer_id: int | None
    customer_name: str | None
    customer_country: str | None
    customer_payment_terms: str | None
    incoterms: str
    port_of_loading: str
    port_of_discharge: str | None
    requested_delivery_days: int | None
    requested_delivery_text: str | None
    requires_manual_surcharge: bool
    surcharge_amount: str
    surcharge_note: str | None
    surcharge_confirmed: bool
    selection_mode: str
    cancel_reason: str | None
    cancelled_at: datetime | None
    created_at: datetime
    updated_at: datetime
    items: list[CaseItemResponse]
    documents: list[CaseDocumentSummary]
    clarifications: list[CaseClarificationSummary]
    supplier_rfqs: list[SrfqItem]
    supplier_quotes: list[SupplierQuoteCompareEntryResponse]
    quotations: list[QuotationResponse]
    purchase_orders: list[PurchaseOrderResponse]
    invoices: list[InvoiceResponse]
    email_drafts: list[EmailDraftResponse]
    agent_runs: list[CaseAgentRunSummary]
