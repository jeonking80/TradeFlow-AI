"""Trade document ORM models (quotations, purchase orders, commercial invoices)."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")
JSONB_COMPAT = JSONB().with_variant(JSON(), "sqlite")


class Quotation(Base):
    """Customer quotation with immutable versioning and deterministic Decimal totals."""

    __tablename__ = "quotations"
    __table_args__ = (
        CheckConstraint("version >= 1", name="quotations_version_min"),
        CheckConstraint(
            "status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'SUPERSEDED')",
            name="quotations_status_check",
        ),
        CheckConstraint("currency = 'USD'", name="quotations_currency_usd"),
        CheckConstraint("applied_markup_rate >= 0", name="quotations_markup_non_negative"),
        CheckConstraint("total_cost >= 0", name="quotations_total_cost_non_negative"),
        CheckConstraint("total_sell > 0", name="quotations_total_sell_positive"),
        CheckConstraint("surcharge_amount >= 0", name="quotations_surcharge_non_negative"),
        CheckConstraint(
            "grand_total = total_sell + surcharge_amount",
            name="quotations_grand_total_formula",
        ),
        UniqueConstraint("case_id", "version", name="quotations_case_id_version_key"),
        Index("idx_quotations_case_id", "case_id"),
        Index("idx_quotations_status", "status"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    quotation_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id", ondelete="CASCADE"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="PENDING_APPROVAL",
        server_default=text("'PENDING_APPROVAL'"),
    )
    currency: Mapped[str] = mapped_column(
        CHAR(3),
        nullable=False,
        default="USD",
        server_default=text("'USD'"),
    )
    incoterms: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="FOB Busan",
        server_default=text("'FOB Busan'"),
    )
    port_of_loading: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="Busan, Republic of Korea",
        server_default=text("'Busan, Republic of Korea'"),
    )
    port_of_discharge: Mapped[str | None] = mapped_column(String(100), nullable=True)
    delivery_terms: Mapped[str | None] = mapped_column(String(150), nullable=True)
    payment_terms: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
        default="T/T 30 days",
        server_default=text("'T/T 30 days'"),
    )
    valid_until: Mapped[date] = mapped_column(Date, nullable=False)
    applied_markup_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    total_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_sell: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    surcharge_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    surcharge_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    grand_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    gross_profit: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    gross_margin_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    min_gross_margin_threshold: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("15.00"),
        server_default=text("15.00"),
    )
    is_below_min_margin: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    requires_manual_surcharge: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    surcharge_confirmed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    pdf_storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    email_reply_draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approval_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    items: Mapped[list["QuotationItem"]] = relationship(
        "QuotationItem",
        back_populates="quotation",
        cascade="all, delete-orphan",
    )


class QuotationItem(Base):
    """Line item breakdown for a customer quotation."""

    __tablename__ = "quotation_items"
    __table_args__ = (
        CheckConstraint("line_no >= 1", name="quotation_items_line_no_min"),
        CheckConstraint(
            "fulfillment_source IN ('INVENTORY', 'PROCUREMENT')",
            name="quotation_items_fulfillment_source_check",
        ),
        CheckConstraint("quantity > 0", name="quotation_items_quantity_positive"),
        CheckConstraint("unit_cost >= 0", name="quotation_items_unit_cost_non_negative"),
        CheckConstraint("markup_rate >= 0", name="quotation_items_markup_rate_non_negative"),
        CheckConstraint("unit_sell_price > 0", name="quotation_items_unit_sell_positive"),
        CheckConstraint("line_cost >= 0", name="quotation_items_line_cost_non_negative"),
        CheckConstraint("line_sell > 0", name="quotation_items_line_sell_positive"),
        UniqueConstraint(
            "quotation_id",
            "line_no",
            name="quotation_items_quotation_id_line_no_key",
        ),
        Index("idx_quotation_items_quotation_id", "quotation_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    quotation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("quotations.id", ondelete="CASCADE"),
        nullable=False,
    )
    case_item_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_case_items.id"),
        nullable=False,
    )
    product_cache_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("products_cache.id"),
        nullable=False,
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    part_number: Mapped[str] = mapped_column(String(100), nullable=False)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    hs_code: Mapped[str] = mapped_column(String(20), nullable=False)
    origin_country: Mapped[str] = mapped_column(String(100), nullable=False)
    fulfillment_source: Mapped[str] = mapped_column(String(20), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="EA",
        server_default=text("'EA'"),
    )
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    markup_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    unit_sell_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    line_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    line_sell: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    origin_mismatch_flag: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    quotation: Mapped["Quotation"] = relationship("Quotation", back_populates="items")


class PurchaseOrder(Base):
    """Purchase order (PROCUREMENT items only) with UUID idempotency key for Mock ERP sync."""

    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint("currency = 'USD'", name="purchase_orders_currency_usd"),
        CheckConstraint("total_amount >= 0", name="purchase_orders_total_non_negative"),
        CheckConstraint(
            "status IN ('CREATED', 'ERP_SYNC_PENDING', 'ERP_SYNCED', "
            "'ERP_SYNC_FAILED', 'CANCELLED')",
            name="purchase_orders_status_check",
        ),
        Index("idx_purchase_orders_case_id", "case_id"),
        Index("idx_purchase_orders_status", "status"),
        Index(
            "uq_purchase_orders_case_supplier_active",
            "case_id",
            "erp_supplier_id",
            unique=True,
            postgresql_where=text("status != 'CANCELLED'"),
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    po_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id"),
        nullable=False,
    )
    quotation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("quotations.id"),
        nullable=False,
    )
    erp_supplier_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    erp_supplier_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    supplier_name: Mapped[str] = mapped_column(String(200), nullable=False)
    currency: Mapped[str] = mapped_column(
        CHAR(3),
        nullable=False,
        default="USD",
        server_default=text("'USD'"),
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    delivery_terms: Mapped[str | None] = mapped_column(String(150), nullable=True)
    expected_delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    payment_terms: Mapped[str | None] = mapped_column(String(150), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="CREATED",
        server_default=text("'CREATED'"),
    )
    idempotency_key: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        unique=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    erp_po_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    erp_po_no: Mapped[str | None] = mapped_column(String(32), nullable=True)
    erp_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pdf_storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    items: Mapped[list["PurchaseOrderItem"]] = relationship(
        "PurchaseOrderItem",
        back_populates="purchase_order",
        cascade="all, delete-orphan",
    )


class PurchaseOrderItem(Base):
    """Line items for a purchase order (PROCUREMENT items only)."""

    __tablename__ = "purchase_order_items"
    __table_args__ = (
        CheckConstraint("line_no >= 1", name="purchase_order_items_line_no_min"),
        CheckConstraint("quantity > 0", name="purchase_order_items_quantity_positive"),
        CheckConstraint("unit_cost >= 0", name="purchase_order_items_unit_cost_non_negative"),
        CheckConstraint("line_total >= 0", name="purchase_order_items_line_total_non_negative"),
        UniqueConstraint(
            "purchase_order_id",
            "line_no",
            name="purchase_order_items_purchase_order_id_line_no_key",
        ),
        Index("idx_purchase_order_items_po_id", "purchase_order_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    purchase_order_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("purchase_orders.id", ondelete="CASCADE"),
        nullable=False,
    )
    case_item_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_case_items.id"),
        nullable=False,
    )
    product_cache_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("products_cache.id"),
        nullable=False,
    )
    erp_product_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    part_number: Mapped[str] = mapped_column(String(100), nullable=False)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="EA",
        server_default=text("'EA'"),
    )
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    purchase_order: Mapped["PurchaseOrder"] = relationship("PurchaseOrder", back_populates="items")


class CommercialInvoice(Base):
    """Commercial invoice closing an ordered deal with trade fields and formula constraint."""

    __tablename__ = "commercial_invoices"
    __table_args__ = (
        CheckConstraint("currency = 'USD'", name="commercial_invoices_currency_usd"),
        CheckConstraint("subtotal_amount > 0", name="commercial_invoices_subtotal_positive"),
        CheckConstraint("surcharge_amount >= 0", name="commercial_invoices_surcharge_non_negative"),
        CheckConstraint("status IN ('ISSUED', 'VOID')", name="commercial_invoices_status_check"),
        CheckConstraint(
            "total_amount = subtotal_amount + surcharge_amount",
            name="commercial_invoices_total_formula",
        ),
        Index("idx_commercial_invoices_case_id", "case_id"),
        Index("idx_commercial_invoices_issued_at", desc("issued_at")),
        Index(
            "uq_commercial_invoices_case_active",
            "case_id",
            unique=True,
            postgresql_where=text("status != 'VOID'"),
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    invoice_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id"),
        nullable=False,
    )
    quotation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("quotations.id"),
        nullable=False,
    )
    customer_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("customers.id"),
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(
        CHAR(3),
        nullable=False,
        default="USD",
        server_default=text("'USD'"),
    )
    incoterms: Mapped[str] = mapped_column(String(50), nullable=False)
    port_of_loading: Mapped[str] = mapped_column(String(100), nullable=False)
    port_of_discharge: Mapped[str] = mapped_column(String(100), nullable=False)
    shipment_date: Mapped[date] = mapped_column(Date, nullable=False)
    vessel_or_flight: Mapped[str | None] = mapped_column(String(120), nullable=True)
    payment_terms: Mapped[str] = mapped_column(String(150), nullable=False)
    subtotal_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    surcharge_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    items_snapshot_json: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB_COMPAT,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="ISSUED",
        server_default=text("'ISSUED'"),
    )
    pdf_storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    issued_by: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=False,
    )
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
