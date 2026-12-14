"""Pydantic v2 response DTOs for Mock ERP Read APIs."""

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, ConfigDict


def format_money(value: Decimal | None) -> str | None:
    """Serialize Decimal currency amounts to fixed 2-decimal USD strings using ROUND_HALF_UP."""
    if value is None:
        return None
    quantized = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{quantized:.2f}"


def ensure_utc(dt: datetime) -> datetime:
    """Normalize naive datetimes (e.g. SQLite tests) to UTC for ISO 8601 output."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class ProductItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    part_number: str
    product_name: str
    spec: str | None = None
    category: str | None = None
    unit: str
    manufacturer: str | None = None
    is_active: bool
    updated_at: datetime


class ProductListResponse(BaseModel):
    items: list[ProductItem]
    total: int


class InventoryItem(BaseModel):
    product_id: int
    part_number: str
    on_hand_qty: int
    reserved_qty: int
    available_qty: int
    avg_purchase_price: str | None = None
    updated_at: datetime


class InventoryListResponse(BaseModel):
    items: list[InventoryItem]


class SupplierItem(BaseModel):
    id: int
    supplier_code: str
    supplier_name: str
    country: str | None = None
    contact_email: str | None = None
    default_lead_time_days: int
    is_active: bool
    lead_time_days: int | None = None
    last_quoted_price: str | None = None
    is_preferred: bool | None = None
    product_count: int


class SupplierListResponse(BaseModel):
    items: list[SupplierItem]
    total: int


class PurchasePriceItem(BaseModel):
    id: int
    product_id: int
    part_number: str
    supplier_id: int
    supplier_code: str
    supplier_name: str
    unit_price: str
    currency: str
    effective_date: date
    source_po_id: int | None = None
    created_at: datetime


class PurchasePriceListResponse(BaseModel):
    items: list[PurchasePriceItem]
    total: int
