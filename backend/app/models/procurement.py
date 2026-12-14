"""Supplier procurement ORM models (supplier_rfqs, supplier_quotes, supplier_quote_items)."""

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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")
JSONB_COMPAT = JSONB().with_variant(JSON(), "sqlite")


class SupplierRfq(Base):
    """Supplier Request for Quotation (SRFQ) draft and tracking."""

    __tablename__ = "supplier_rfqs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('DRAFT', 'SENT_CONFIRMED', 'QUOTED', 'OVERDUE', 'CANCELLED')",
            name="supplier_rfqs_status_check",
        ),
        Index("idx_supplier_rfqs_case_id", "case_id"),
        Index("idx_supplier_rfqs_status_due", "status", "due_date"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    srfq_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id", ondelete="CASCADE"),
        nullable=False,
    )
    erp_supplier_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    erp_supplier_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    supplier_name: Mapped[str] = mapped_column(String(200), nullable=False)
    supplier_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="DRAFT",
        server_default=text("'DRAFT'"),
    )
    items_snapshot_json: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB_COMPAT,
        nullable=False,
    )
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    email_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email_body_draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    pdf_storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reminder_draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_confirmed_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    sent_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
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


class SupplierQuote(Base):
    """Supplier quote header and deterministic comparison ranking."""

    __tablename__ = "supplier_quotes"
    __table_args__ = (
        CheckConstraint("currency = 'USD'", name="supplier_quotes_currency_usd"),
        CheckConstraint("total_amount >= 0", name="supplier_quotes_total_non_negative"),
        CheckConstraint(
            "lead_time_days IS NULL OR lead_time_days > 0",
            name="supplier_quotes_lead_time_positive",
        ),
        Index("idx_supplier_quotes_case_id", "case_id"),
        Index("idx_supplier_quotes_rank", "case_id", "comparison_rank"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id", ondelete="CASCADE"),
        nullable=False,
    )
    supplier_rfq_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("supplier_rfqs.id", ondelete="SET NULL"),
        nullable=True,
    )
    document_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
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
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lead_time_text: Mapped[str | None] = mapped_column(String(100), nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_complete_quote: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("TRUE"),
    )
    comparison_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_recommended: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    is_selected: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    has_origin_mismatch: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    selected_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    selected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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

    items: Mapped[list["SupplierQuoteItem"]] = relationship(
        "SupplierQuoteItem",
        back_populates="supplier_quote",
        cascade="all, delete-orphan",
    )


class SupplierQuoteItem(Base):
    """Line item pricing and origin country returned in a supplier quote."""

    __tablename__ = "supplier_quote_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="supplier_quote_items_quantity_positive"),
        CheckConstraint("unit_price >= 0", name="supplier_quote_items_unit_price_non_negative"),
        CheckConstraint("line_total >= 0", name="supplier_quote_items_line_total_non_negative"),
        UniqueConstraint(
            "supplier_quote_id",
            "case_item_id",
            name="supplier_quote_items_supplier_quote_id_case_item_id_key",
        ),
        Index("idx_supplier_quote_items_quote_id", "supplier_quote_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    supplier_quote_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("supplier_quotes.id", ondelete="CASCADE"),
        nullable=False,
    )
    case_item_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_case_items.id", ondelete="CASCADE"),
        nullable=False,
    )
    product_cache_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("products_cache.id"),
        nullable=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    quoted_origin: Mapped[str | None] = mapped_column(String(100), nullable=True)
    origin_mismatch_flag: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    supplier_quote: Mapped["SupplierQuote"] = relationship("SupplierQuote", back_populates="items")
