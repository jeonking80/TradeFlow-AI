"""Pydantic v2 schemas for customer quotations, immutable versioning, and approval."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class QuotationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: int = Field(ge=1)
    markup_rate: Decimal | None = Field(default=None, ge=Decimal("0.00"), le=Decimal("999.99"))
    incoterms: str | None = Field(default=None, min_length=2, max_length=50)
    port_of_loading: str | None = Field(default=None, min_length=2, max_length=100)
    port_of_discharge: str | None = Field(default=None, max_length=100)
    surcharge_amount: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    surcharge_note: str | None = Field(default=None, max_length=255)
    surcharge_confirmed: bool | None = None
    payment_terms: str | None = Field(default=None, min_length=1, max_length=150)
    validity_days: int | None = Field(default=None, ge=1, le=365)


class QuotationPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    markup_rate: Decimal | None = Field(default=None, ge=Decimal("0.00"), le=Decimal("999.99"))
    incoterms: str | None = Field(default=None, min_length=2, max_length=50)
    port_of_loading: str | None = Field(default=None, min_length=2, max_length=100)
    port_of_discharge: str | None = Field(default=None, max_length=100)
    surcharge_amount: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    surcharge_note: str | None = Field(default=None, max_length=255)
    surcharge_confirmed: bool | None = None
    payment_terms: str | None = Field(default=None, min_length=1, max_length=150)
    validity_days: int | None = Field(default=None, ge=1, le=365)


class QuotationItemResponse(BaseModel):
    id: int
    case_item_id: int
    line_no: int
    part_number: str
    product_name: str
    hs_code: str
    origin_country: str
    fulfillment_source: str
    quantity: int
    unit: str
    unit_cost: str
    unit_sell_price: str
    line_total: str


class QuotationResponse(BaseModel):
    id: int
    quotation_id: int
    quotation_no: str
    case_id: int
    version: int
    status: str
    currency: str
    incoterms: str
    port_of_loading: str
    port_of_discharge: str | None
    requires_manual_surcharge: bool
    surcharge_amount: str
    surcharge_note: str | None
    surcharge_confirmed: bool
    delivery_lead_time_days: int | None
    delivery_lead_time_text: str | None
    payment_terms: str
    validity_days: int
    valid_until: date
    applied_markup_rate: str
    total_cost: str
    total_sell: str
    grand_total: str
    gross_profit: str
    gross_margin_rate: str
    min_gross_margin_rate: str
    is_below_min_margin: bool
    required_approver_role: str
    approved_by: int | None
    approved_at: datetime | None
    approval_comment: str | None
    created_at: datetime
    items: list[QuotationItemResponse]


class QuotationListResponse(BaseModel):
    items: list[QuotationResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class QuotationApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval_comment: str | None = Field(default=None, max_length=1000)
    generate_reply_email_draft: bool = True


class QuotationApproveResponse(BaseModel):
    quotation_id: int
    quotation_no: str
    version: int
    status: str
    approved_by: int
    approved_role: str
    approved_at: datetime
    case_status: str
    reply_email_draft_id: int | None


class QuotationRejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reject_reason: str = Field(min_length=1, max_length=1000)
    cancel_case: bool = False

    @field_validator("reject_reason")
    @classmethod
    def validate_reject_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("reject_reason must not be blank.")
        return cleaned


class QuotationRejectResponse(BaseModel):
    quotation_id: int
    quotation_no: str
    status: str
    case_status: str
