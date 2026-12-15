import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    desc,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

# Use BIGSERIAL in PostgreSQL and INTEGER PRIMARY KEY AUTOINCREMENT in SQLite tests.
BigIntPK = BigInteger().with_variant(Integer(), "sqlite")
JsonBVariant = JSON().with_variant(JSONB(), "postgresql")


class ErpProduct(Base):
    """mock_erp.erp_products — ERP 품목 원장."""

    __tablename__ = "erp_products"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    part_number: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str | None] = mapped_column(String(80), nullable=True)
    specification: Mapped[str | None] = mapped_column(Text, nullable=True)
    manufacturer: Mapped[str | None] = mapped_column(String(150), nullable=True)
    unit: Mapped[str] = mapped_column(String(20), nullable=False, default="EA", server_default="EA")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    inventory: Mapped["ErpInventory | None"] = relationship(
        back_populates="product", uselist=False, cascade="all, delete-orphan"
    )
    product_suppliers: Mapped[list["ErpProductSupplier"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    price_history: Mapped[list["ErpPurchasePriceHistory"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


class ErpSupplier(Base):
    """mock_erp.erp_suppliers — ERP 공급업체 원장."""

    __tablename__ = "erp_suppliers"
    __table_args__ = (
        CheckConstraint("default_lead_time_days > 0", name="ck_erp_suppliers_lead_time_pos"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    supplier_code: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    supplier_name: Mapped[str] = mapped_column(String(200), nullable=False)
    country: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contact_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    default_lead_time_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=21, server_default="21"
    )
    payment_terms: Mapped[str] = mapped_column(
        String(150), nullable=False, default="T/T 30 days", server_default="T/T 30 days"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    product_suppliers: Mapped[list["ErpProductSupplier"]] = relationship(
        back_populates="supplier", cascade="all, delete-orphan"
    )
    purchase_orders: Mapped[list["ErpPurchaseOrder"]] = relationship(back_populates="supplier")
    price_history: Mapped[list["ErpPurchasePriceHistory"]] = relationship(
        back_populates="supplier", cascade="all, delete-orphan"
    )


class ErpProductSupplier(Base):
    """mock_erp.erp_product_suppliers — 품목별 등록 공급업체 매핑."""

    __tablename__ = "erp_product_suppliers"
    __table_args__ = (
        UniqueConstraint("product_id", "supplier_id", name="uq_erp_product_suppliers_prod_sup"),
        CheckConstraint(
            "last_unit_price IS NULL OR last_unit_price >= 0",
            name="ck_erp_product_suppliers_price_nonneg",
        ),
        CheckConstraint("currency = 'USD'", name="ck_erp_product_suppliers_currency_usd"),
        CheckConstraint(
            "lead_time_days IS NULL OR lead_time_days > 0",
            name="ck_erp_product_suppliers_lead_time_pos",
        ),
        Index("idx_erp_product_suppliers_product", "product_id"),
        Index("idx_erp_product_suppliers_supplier", "supplier_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        BigIntPK, ForeignKey("erp_products.id", ondelete="CASCADE"), nullable=False
    )
    supplier_id: Mapped[int] = mapped_column(
        BigIntPK, ForeignKey("erp_suppliers.id", ondelete="CASCADE"), nullable=False
    )
    supplier_part_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, default="USD", server_default="USD")
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_preferred: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    product: Mapped[ErpProduct] = relationship(back_populates="product_suppliers")
    supplier: Mapped[ErpSupplier] = relationship(back_populates="product_suppliers")


class ErpInventory(Base):
    """mock_erp.erp_inventory — ERP 가용재고 원장 (SoT: Mock ERP)."""

    __tablename__ = "erp_inventory"
    __table_args__ = (
        CheckConstraint("on_hand_qty >= 0", name="ck_erp_inventory_on_hand_nonneg"),
        CheckConstraint("reserved_qty >= 0", name="ck_erp_inventory_reserved_nonneg"),
        CheckConstraint(
            "avg_purchase_price IS NULL OR avg_purchase_price >= 0",
            name="ck_erp_inventory_avg_price_nonneg",
        ),
        CheckConstraint("currency = 'USD'", name="ck_erp_inventory_currency_usd"),
        CheckConstraint("on_hand_qty >= reserved_qty", name="ck_erp_inventory_on_hand_ge_reserved"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        BigIntPK, ForeignKey("erp_products.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    warehouse_code: Mapped[str] = mapped_column(
        String(50), nullable=False, default="BUSAN-MAIN", server_default="BUSAN-MAIN"
    )
    on_hand_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    reserved_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    available_qty: Mapped[int] = mapped_column(
        Integer, Computed("on_hand_qty - reserved_qty", persisted=True), nullable=False
    )
    avg_purchase_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, default="USD", server_default="USD")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    product: Mapped[ErpProduct] = relationship(back_populates="inventory")


class ErpPurchaseOrder(Base):
    """mock_erp.erp_purchase_orders — ERP 발주 원장 (UNIQUE idempotency_key)."""

    __tablename__ = "erp_purchase_orders"
    __table_args__ = (
        CheckConstraint("currency = 'USD'", name="ck_erp_purchase_orders_currency_usd"),
        CheckConstraint("total_amount >= 0", name="ck_erp_purchase_orders_total_nonneg"),
        CheckConstraint(
            "status IN ('REGISTERED', 'CONFIRMED', 'RECEIVED', 'CANCELLED')",
            name="ck_erp_purchase_orders_status",
        ),
        Index("idx_erp_purchase_orders_supplier", "supplier_id"),
        Index("idx_erp_purchase_orders_external_po", "external_po_no"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    erp_po_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    external_po_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    idempotency_key: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, unique=True)
    request_payload_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    supplier_id: Mapped[int] = mapped_column(
        BigIntPK, ForeignKey("erp_suppliers.id"), nullable=False
    )
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, default="USD", server_default="USD")
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    expected_delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    items_json: Mapped[list[dict[str, object]]] = mapped_column(JsonBVariant, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="REGISTERED", server_default="REGISTERED"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    supplier: Mapped[ErpSupplier] = relationship(back_populates="purchase_orders")
    price_history_entries: Mapped[list["ErpPurchasePriceHistory"]] = relationship(
        back_populates="source_po"
    )


class ErpPurchasePriceHistory(Base):
    """mock_erp.erp_purchase_price_history — ERP 구매단가 이력 (SoT: Mock ERP)."""

    __tablename__ = "erp_purchase_price_history"
    __table_args__ = (
        CheckConstraint("unit_price > 0", name="ck_erp_purchase_price_history_unit_price_pos"),
        CheckConstraint("currency = 'USD'", name="ck_erp_purchase_price_history_currency_usd"),
        Index("idx_erp_price_history_prod_date", "product_id", desc("effective_date")),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        BigIntPK, ForeignKey("erp_products.id", ondelete="CASCADE"), nullable=False
    )
    supplier_id: Mapped[int] = mapped_column(
        BigIntPK, ForeignKey("erp_suppliers.id", ondelete="CASCADE"), nullable=False
    )
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, default="USD", server_default="USD")
    source_po_id: Mapped[int | None] = mapped_column(
        BigIntPK, ForeignKey("erp_purchase_orders.id", ondelete="SET NULL"), nullable=True
    )
    effective_date: Mapped[date] = mapped_column(
        Date, nullable=False, default=date.today, server_default=func.current_date()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    product: Mapped[ErpProduct] = relationship(back_populates="price_history")
    supplier: Mapped[ErpSupplier] = relationship(back_populates="price_history")
    source_po: Mapped[ErpPurchaseOrder | None] = relationship(
        back_populates="price_history_entries"
    )


class ErpInventoryReservation(Base):
    """mock_erp.erp_inventory_reservations — Idempotent inventory reservation ledger."""

    __tablename__ = "erp_inventory_reservations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('RESERVED', 'RELEASED')",
            name="ck_erp_inventory_reservations_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    items_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="RESERVED", server_default="RESERVED"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    released_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
