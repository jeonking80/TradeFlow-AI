"""RFQ case and document ORM models (rfq_cases, rfq_case_items, documents)."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    desc,
    func,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.enums import CaseStatus, DocumentType

BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")
JSONB_COMPAT = JSONB().with_variant(JSON(), "sqlite")

CASE_STATUS_ENUM = SAEnum(
    CaseStatus,
    name="case_status",
    native_enum=True,
    create_type=False,
    values_callable=lambda e: [member.value for member in e],
)

DOCUMENT_TYPE_ENUM = SAEnum(
    DocumentType,
    name="document_type",
    native_enum=True,
    create_type=False,
    values_callable=lambda e: [member.value for member in e],
)


class RfqCase(Base):
    """Trade deal/case entity managed across the 8-state lifecycle."""

    __tablename__ = "rfq_cases"
    __table_args__ = (
        CheckConstraint(
            "requested_delivery_days IS NULL OR requested_delivery_days > 0",
            name="rfq_cases_requested_delivery_days_positive",
        ),
        CheckConstraint("surcharge_amount >= 0", name="rfq_cases_surcharge_non_negative"),
        CheckConstraint(
            "selection_mode IN ('SINGLE', 'SPLIT')",
            name="rfq_cases_selection_mode_check",
        ),
        Index("idx_rfq_cases_status", "status"),
        Index("idx_rfq_cases_customer_id", "customer_id"),
        Index("idx_rfq_cases_created_at", desc("created_at")),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    case_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    customer_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("customers.id"),
        nullable=True,
    )
    raw_customer_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source_document_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "documents.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_rfq_cases_source_document",
        ),
        nullable=True,
    )
    status: Mapped[CaseStatus] = mapped_column(
        CASE_STATUS_ENUM,
        nullable=False,
        default=CaseStatus.RECEIVED,
        server_default=text("'RECEIVED'"),
    )
    previous_status: Mapped[CaseStatus | None] = mapped_column(CASE_STATUS_ENUM, nullable=True)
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
    requested_delivery_text: Mapped[str | None] = mapped_column(String(200), nullable=True)
    requested_delivery_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    requires_manual_surcharge: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    surcharge_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )
    surcharge_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    surcharge_confirmed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    selection_mode: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="SINGLE",
        server_default=text("'SINGLE'"),
    )
    selected_supplier_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    assigned_to: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    ordered_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    ordered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancelled_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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

    items: Mapped[list["RfqCaseItem"]] = relationship(
        "RfqCaseItem",
        back_populates="case",
        cascade="all, delete-orphan",
    )


class RfqCaseItem(Base):
    """Line item belonging to an RFQ case with line-level inventory/procurement sourcing."""

    __tablename__ = "rfq_case_items"
    __table_args__ = (
        CheckConstraint("line_no >= 1", name="rfq_case_items_line_no_min"),
        CheckConstraint("quantity > 0", name="rfq_case_items_quantity_positive"),
        CheckConstraint(
            "erp_available_qty IS NULL OR erp_available_qty >= 0",
            name="rfq_case_items_erp_available_non_negative",
        ),
        CheckConstraint(
            "fulfillment_source IN ('PENDING', 'INVENTORY', 'PROCUREMENT')",
            name="rfq_case_items_fulfillment_source_check",
        ),
        CheckConstraint(
            "confirmed_unit_cost IS NULL OR confirmed_unit_cost >= 0",
            name="rfq_case_items_confirmed_cost_non_negative",
        ),
        UniqueConstraint("case_id", "line_no", name="rfq_case_items_case_id_line_no_key"),
        Index("idx_rfq_case_items_case_id", "case_id"),
        Index("idx_rfq_case_items_product_cache_id", "product_cache_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id", ondelete="CASCADE"),
        nullable=False,
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    raw_part_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    product_cache_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("products_cache.id"),
        nullable=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="EA",
        server_default=text("'EA'"),
    )
    erp_available_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fulfillment_source: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        server_default=text("'PENDING'"),
    )
    confirmed_unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    selected_supplier_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    selected_quote_item_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "supplier_quote_items.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_rfq_case_items_selected_quote_item",
        ),
        nullable=True,
    )
    match_confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    is_uncertain: Mapped[bool] = mapped_column(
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
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    case: Mapped["RfqCase"] = relationship("RfqCase", back_populates="items")


class Document(Base):
    """Uploaded document with SHA-256 deduplication, OCR confidence, and LLM extraction."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint("file_size_bytes > 0", name="documents_file_size_positive"),
        CheckConstraint(
            "extraction_method IS NULL OR extraction_method IN "
            "('PYMUPDF', 'TESSERACT_OCR', 'OPENPYXL', 'PLAIN_TEXT')",
            name="documents_extraction_method_check",
        ),
        CheckConstraint(
            "ocr_confidence IS NULL OR (ocr_confidence >= 0 AND ocr_confidence <= 100)",
            name="documents_ocr_confidence_range",
        ),
        CheckConstraint(
            "review_status IN ('PENDING_REVIEW', 'CONFIRMED')",
            name="documents_review_status_check",
        ),
        Index("idx_documents_case_id", "case_id"),
        Index("idx_documents_type", "document_type"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    case_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id", ondelete="SET NULL"),
        nullable=True,
    )
    document_type: Mapped[DocumentType] = mapped_column(DOCUMENT_TYPE_ENUM, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False, unique=True)
    extraction_method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    is_uncertain: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    extracted_json: Mapped[dict[str, object] | None] = mapped_column(JSONB_COMPAT, nullable=True)
    uncertain_fields: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB_COMPAT,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    missing_fields: Mapped[list[str]] = mapped_column(
        JSONB_COMPAT,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    injection_warning: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    review_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING_REVIEW",
        server_default=text("'PENDING_REVIEW'"),
    )
    reviewed_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    uploaded_by: Mapped[int | None] = mapped_column(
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
