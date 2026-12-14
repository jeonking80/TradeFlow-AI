"""Pydantic v2 schemas for purchase orders (PROCUREMENT items only)."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field


class PurchaseOrderCreateRequest(BaseModel):
    case_id: int = Field(ge=1)
    expected_delivery_date: date | None = None
    notes: str | None = Field(default=None, max_length=1000)


class PurchaseOrderItemResponse(BaseModel):
    id: int
    case_item_id: int
    line_no: int
    part_number: str
    product_name: str
    quantity: int
    unit: str
    unit_cost: str
    line_total: str


class PurchaseOrderResponse(BaseModel):
    id: int
    po_id: int
    po_no: str
    case_id: int
    erp_supplier_id: int
    erp_supplier_code: str | None
    supplier_name: str
    currency: str
    total_amount: str
    idempotency_key: str
    status: str
    erp_po_no: str | None
    expected_delivery_date: date | None
    notes: str | None
    items: list[PurchaseOrderItemResponse]
    created_at: datetime


class PurchaseOrderCreateResponse(PurchaseOrderResponse):
    """Single-supplier convenience response plus full list for split-supplier orders."""

    purchase_orders: list[PurchaseOrderResponse]
    excluded_inventory_item_count: int


class PurchaseOrderListResponse(BaseModel):
    items: list[PurchaseOrderResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
