"""Master data and auth ORM models (users, customers, products_cache, product_trade_meta)."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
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
    func,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.enums import UserRole

BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")
JSONB_COMPAT = JSONB().with_variant(JSON(), "sqlite")

USER_ROLE_ENUM = SAEnum(
    UserRole,
    name="user_role",
    native_enum=True,
    create_type=False,
    values_callable=lambda e: [member.value for member in e],
)


class User(Base):
    """System user with STAFF or MANAGER role."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(100), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        USER_ROLE_ENUM,
        nullable=False,
        default=UserRole.STAFF,
        server_default=text("'STAFF'"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("TRUE"),
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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


class Customer(Base):
    """Overseas customer master (Source of Truth: TradeFlow AI DB)."""

    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint("status IN ('DRAFT', 'ACTIVE', 'INACTIVE')", name="customers_status_check"),
        Index(
            "uq_customers_company_name_lower",
            func.lower(text("company_name")),
            unique=True,
        ),
        Index(
            "idx_customers_company_name_trgm",
            "company_name",
            postgresql_using="gin",
            postgresql_ops={"company_name": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    company_name: Mapped[str] = mapped_column(String(200), nullable=False)
    country: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contact_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    default_incoterms: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="FOB Busan",
        server_default=text("'FOB Busan'"),
    )
    default_payment_terms: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
        default="T/T 30 days",
        server_default=text("'T/T 30 days'"),
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="DRAFT",
        server_default=text("'DRAFT'"),
    )
    is_new_customer: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    approved_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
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

    approver: Mapped["User | None"] = relationship("User", foreign_keys=[approved_by])


class ProductCache(Base):
    """Synchronized cache of Mock ERP product master & registered suppliers."""

    __tablename__ = "products_cache"
    __table_args__ = (
        Index(
            "idx_products_cache_part_number_trgm",
            "part_number",
            postgresql_using="gin",
            postgresql_ops={"part_number": "gin_trgm_ops"},
        ),
        Index(
            "idx_products_cache_product_name_trgm",
            "product_name",
            postgresql_using="gin",
            postgresql_ops={"product_name": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    erp_product_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    part_number: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str | None] = mapped_column(String(80), nullable=True)
    specification: Mapped[str | None] = mapped_column(Text, nullable=True)
    manufacturer: Mapped[str | None] = mapped_column(String(150), nullable=True)
    unit: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="EA",
        server_default=text("'EA'"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("TRUE"),
    )
    suppliers_json: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB_COMPAT,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    synced_at: Mapped[datetime] = mapped_column(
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

    trade_meta: Mapped["ProductTradeMeta | None"] = relationship(
        "ProductTradeMeta",
        back_populates="product",
        uselist=False,
        cascade="all, delete-orphan",
    )


class ProductTradeMeta(Base):
    """TradeFlow-owned trade metadata per product (HS code, origin country, markup override)."""

    __tablename__ = "product_trade_meta"
    __table_args__ = (
        CheckConstraint(
            "default_markup_rate IS NULL OR default_markup_rate >= 0",
            name="product_trade_meta_markup_non_negative",
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    product_cache_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("products_cache.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    hs_code: Mapped[str] = mapped_column(String(20), nullable=False)
    origin_country: Mapped[str] = mapped_column(String(100), nullable=False)
    default_markup_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(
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

    product: Mapped["ProductCache"] = relationship("ProductCache", back_populates="trade_meta")
