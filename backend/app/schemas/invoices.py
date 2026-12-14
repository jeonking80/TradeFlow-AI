"""Pydantic v2 schemas for commercial invoices."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field


class InvoiceCreateRequest(BaseModel):
    case_id: int = Field(ge=1)
    shipment_date: date
    vessel_or_flight: str | None = Field(default=None, max_length=120)
    payment_terms: str | None = Field(default=None, min_length=1, max_length=150)


class InvoiceItemResponse(BaseModel):
    line_no: int
    case_item_id: int | None = None
    part_number: str
    product_name: str
    hs_code: str
    origin_country: str
    quantity: int
    unit: str = "EA"
    unit_sell_price: str
    line_total: str


class InvoiceResponse(BaseModel):
    id: int
    invoice_id: int
    invoice_no: str
    case_id: int
    quotation_id: int
    quotation_no: str
    currency: str
    incoterms: str
    port_of_loading: str
    port_of_discharge: str
    shipment_date: date
    vessel_or_flight: str | None
    payment_terms: str
    subtotal_amount: str
    surcharge_amount: str
    total_amount: str
    total_sell: str
    grand_total: str
    status: str
    case_status: str
    issued_at: datetime
    created_at: datetime
    items: list[InvoiceItemResponse]


class InvoiceListResponse(BaseModel):
    items: list[InvoiceResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
