"""Product master cache, TradeFlow trade metadata, and ERP proxy schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ErpInventoryResponse(BaseModel):
    """Real-time inventory payload returned by Mock ERP."""

    model_config = ConfigDict(extra="allow")

    product_id: int | None = None
    part_number: str
    on_hand_qty: int
    reserved_qty: int
    available_qty: int
    avg_purchase_price: str | None = None
    updated_at: str | None = None


class ErpSupplierResponse(BaseModel):
    """Supplier record returned by Mock ERP."""

    model_config = ConfigDict(extra="allow")

    id: int | None = None
    supplier_code: str
    supplier_name: str
    country: str | None = None
    contact_email: str | None = None
    default_lead_time_days: int | None = None
    is_active: bool = True
    lead_time_days: int | None = None
    last_quoted_price: str | None = None
    is_preferred: bool | None = None
    product_count: int | None = None


class ErpPurchasePriceResponse(BaseModel):
    """Purchase price history entry returned by Mock ERP."""

    model_config = ConfigDict(extra="allow")

    id: int | None = None
    product_id: int | None = None
    part_number: str
    supplier_id: int | None = None
    supplier_code: str
    supplier_name: str
    unit_price: str
    currency: str = "USD"
    effective_date: str
    source_po_id: int | None = None
    created_at: str | None = None


class ProductItemResponse(BaseModel):
    """Synchronized product cache item joined with TradeFlow trade metadata."""

    id: int
    erp_product_id: int
    part_number: str
    product_name: str
    spec: str | None = None
    category: str | None = None
    unit: str
    manufacturer: str | None = None
    is_active: bool
    erp_synced_at: datetime
    hs_code: str | None = None
    origin_country: str | None = None
    trade_meta_notes: str | None = None


class ProductListResponse(BaseModel):
    """Paginated product catalog response."""

    items: list[ProductItemResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class ProductDetailResponse(ProductItemResponse):
    """Product detail combining cached ERP master, TradeFlow trade meta, and live ERP data."""

    product_id: int
    erp_available: bool = True
    realtime_inventory: ErpInventoryResponse | None = None
    registered_suppliers: list[ErpSupplierResponse] = Field(default_factory=list)


class ProductTradeMetaUpdateRequest(BaseModel):
    """Strict schema allowing ONLY TradeFlow-owned trade metadata fields.

    Mock ERP-owned master fields such as `unit`, `part_number`, or `product_name`
    are strictly forbidden (`extra='forbid'`) and yield HTTP 422.
    """

    model_config = ConfigDict(extra="forbid")

    hs_code: str | None = Field(default=None, min_length=1, max_length=20)
    origin_country: str | None = Field(default=None, min_length=1, max_length=100)
    notes: str | None = Field(default=None, max_length=4000)

    @field_validator("hs_code", "origin_country")
    @classmethod
    def strip_non_empty(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be blank.")
        return stripped

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class ProductTradeMetaResponse(BaseModel):
    """Trade metadata record returned after PATCH /products/{id}/trade-meta."""

    id: int
    product_id: int
    product_cache_id: int
    part_number: str
    hs_code: str
    origin_country: str
    notes: str | None = None
    updated_by: int | None = None
    updated_at: datetime


class ProductSuppliersResponse(BaseModel):
    """Registered suppliers and purchase price history for a product."""

    product_id: int
    part_number: str
    suppliers: list[ErpSupplierResponse]
    purchase_prices: list[ErpPurchasePriceResponse]
