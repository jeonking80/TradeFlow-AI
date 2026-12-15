"""Pydantic v2 request and response DTOs for Mock ERP Read/Write APIs."""

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


def format_money(value: Decimal | None) -> str | None:
    """Serialize Decimal currency amounts to fixed 2-decimal USD strings using ROUND_HALF_UP."""
    if value is None:
        return None
    quantized = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{quantized:.2f}"


def quantize_money(value: Decimal) -> Decimal:
    """Quantize a Decimal amount to 2 decimal places using ROUND_HALF_UP."""
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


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


class InventoryReserveItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    part_number: str = Field(min_length=1, max_length=100)
    quantity: int = Field(gt=0)


class InventoryReserveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[InventoryReserveItemRequest] = Field(min_length=1)


class InventoryReserveResponse(BaseModel):
    items: list[InventoryItem]
    replayed: bool = False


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


class PurchasePriceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    part_number: str = Field(min_length=1, max_length=100)
    erp_supplier_code: str = Field(min_length=1, max_length=50)
    unit_price: Decimal = Field(gt=Decimal(0))
    currency: Literal["USD"] = "USD"
    source_erp_po_no: str | None = Field(default=None, max_length=32)
    effective_date: date | None = None


class ErpPurchaseOrderItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    part_number: str = Field(min_length=1, max_length=100)
    quantity: int = Field(gt=0)
    unit_cost: Decimal = Field(gt=Decimal(0))


class ErpPurchaseOrderCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_po_no: str = Field(min_length=1, max_length=32)
    erp_supplier_code: str = Field(min_length=1, max_length=50)
    currency: Literal["USD"] = "USD"
    total_amount: Decimal = Field(ge=Decimal(0))
    expected_delivery_date: date | None = None
    items: list[ErpPurchaseOrderItemCreate] = Field(min_length=1)


class ErpPurchaseOrderRegisterResponse(BaseModel):
    erp_po_id: int
    erp_po_no: str
    external_po_no: str
    idempotency_key: str
    status: str
    idempotent_replay: bool
    registered_at: datetime


class ErpPurchaseOrderDetailItem(BaseModel):
    part_number: str
    quantity: int
    unit_cost: str


class ErpPurchaseOrderDetailResponse(BaseModel):
    id: int
    erp_po_no: str
    external_po_no: str
    idempotency_key: str
    erp_supplier_code: str
    supplier_name: str
    currency: str
    total_amount: str
    expected_delivery_date: date | None = None
    status: str
    items: list[ErpPurchaseOrderDetailItem]
    registered_at: datetime
    updated_at: datetime


class ErpPurchaseOrderListResponse(BaseModel):
    items: list[ErpPurchaseOrderDetailResponse]
    total: int


class FaultInjectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_endpoint: str = Field(
        default="POST /erp/v1/purchase-orders",
        min_length=1,
        max_length=120,
    )
    fail_next_n: int = Field(ge=0, le=100)
    status_code: Literal[500, 502, 503, 504] = 503
    delay_seconds: float = Field(default=0.0, ge=0.0, le=10.0)


class FaultInjectionRuleState(BaseModel):
    target_endpoint: str
    remaining_failures: int
    status_code: int
    delay_seconds: float


class FaultInjectionStatusResponse(BaseModel):
    simulation_enabled: bool
    rules: list[FaultInjectionRuleState]
