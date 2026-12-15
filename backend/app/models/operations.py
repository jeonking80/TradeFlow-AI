"""RAG knowledge, ERP sync logs, automation jobs, and system settings ORM models."""

import uuid
from datetime import datetime
from decimal import Decimal

from pgvector.sqlalchemy import Vector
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
VECTOR_768 = Vector(768).with_variant(Text(), "sqlite")


class KnowledgeDocument(Base):
    """Internal policy/manual/catalog PDF metadata for RAG."""

    __tablename__ = "knowledge_documents"
    __table_args__ = (
        CheckConstraint(
            "category IN ('SALES_POLICY', 'QUOTATION_GUIDE', 'PRODUCT_CATALOG', "
            "'CUSTOMER_GUIDE', 'TRADE_MANUAL', 'OTHER')",
            name="knowledge_documents_category_check",
        ),
        CheckConstraint(
            "page_count IS NULL OR page_count >= 1",
            name="knowledge_documents_page_count_min",
        ),
        CheckConstraint(
            "index_status IN ('PENDING', 'INDEXED', 'FAILED')",
            name="knowledge_documents_index_status_check",
        ),
        CheckConstraint(
            "confidentiality_level IN ('PUBLIC', 'INTERNAL', 'RESTRICTED')",
            name="knowledge_documents_confidentiality_level_check",
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    document_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    confidentiality_level: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="INTERNAL",
        server_default=text("'INTERNAL'"),
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False, unique=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    index_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        server_default=text("'PENDING'"),
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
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

    chunks: Mapped[list["KnowledgeChunk"]] = relationship(
        "KnowledgeChunk",
        back_populates="knowledge_document",
        cascade="all, delete-orphan",
    )


class KnowledgeChunk(Base):
    """Page-level RAG vector chunk stored with pgvector(768) and HNSW cosine index."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        CheckConstraint("page_number >= 1", name="knowledge_chunks_page_number_min"),
        CheckConstraint("chunk_index >= 0", name="knowledge_chunks_chunk_index_non_negative"),
        UniqueConstraint(
            "knowledge_document_id",
            "page_number",
            "chunk_index",
            name="knowledge_chunks_knowledge_document_id_page_number_chunk_in_key",
        ),
        Index("idx_knowledge_chunks_doc_page", "knowledge_document_id", "page_number"),
        Index(
            "idx_knowledge_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    knowledge_document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding: Mapped[list[float]] = mapped_column(VECTOR_768, nullable=False)
    metadata_json: Mapped[dict[str, object]] = mapped_column(
        JSONB_COMPAT,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    knowledge_document: Mapped["KnowledgeDocument"] = relationship(
        "KnowledgeDocument",
        back_populates="chunks",
    )


class RagQueryAuditLog(Base):
    """Security audit log for every RAG knowledge query (Knowledge API and Agent tool)."""

    __tablename__ = "rag_query_audit_logs"
    __table_args__ = (
        CheckConstraint(
            "source IN ('KNOWLEDGE_API', 'AGENT_TOOL')",
            name="rag_query_audit_logs_source_check",
        ),
        CheckConstraint(
            "citation_count >= 0",
            name="rag_query_audit_logs_citation_count_non_negative",
        ),
        CheckConstraint(
            "pii_redaction_count >= 0",
            name="rag_query_audit_logs_pii_redaction_count_non_negative",
        ),
        Index("idx_rag_query_audit_logs_created", desc("created_at")),
        Index("idx_rag_query_audit_logs_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    masked_question: Mapped[str] = mapped_column(Text, nullable=False)
    category_filter: Mapped[str | None] = mapped_column(String(50), nullable=True)
    applied_threshold: Mapped[Decimal] = mapped_column(Numeric(4, 2), nullable=False)
    top_similarity: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    has_sufficient_evidence: Mapped[bool] = mapped_column(Boolean, nullable=False)
    citation_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    cited_documents_json: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB_COMPAT,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    pii_redaction_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class ErpSyncLog(Base):
    """Mock ERP synchronization and idempotent retry audit log."""

    __tablename__ = "erp_sync_logs"
    __table_args__ = (
        CheckConstraint(
            "sync_type IN ('PRODUCTS_SYNC', 'SUPPLIERS_SYNC', 'INVENTORY_CHECK', "
            "'PO_REGISTER', 'PRICE_HISTORY_UPDATE')",
            name="erp_sync_logs_sync_type_check",
        ),
        CheckConstraint(
            "direction IN ('PULL', 'PUSH')",
            name="erp_sync_logs_direction_check",
        ),
        CheckConstraint(
            "status IN ('SUCCESS', 'FAILED', 'RETRYING')",
            name="erp_sync_logs_status_check",
        ),
        Index("idx_erp_sync_logs_type_created", "sync_type", desc("created_at")),
        Index("idx_erp_sync_logs_status", "status"),
        Index("idx_erp_sync_logs_idempotency", "idempotency_key"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    sync_type: Mapped[str] = mapped_column(String(40), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    entity_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    idempotency_key: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    request_payload: Mapped[dict[str, object] | None] = mapped_column(JSONB_COMPAT, nullable=True)
    response_payload: Mapped[dict[str, object] | None] = mapped_column(JSONB_COMPAT, nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    retry_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    triggered_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class AutomationJob(Base):
    """Folder watcher / dropzone RPA job log with partial unique SHA-256 deduplication."""

    __tablename__ = "automation_jobs"
    __table_args__ = (
        CheckConstraint(
            "job_type IN ('WATCH_CUSTOMER_RFQ', 'WATCH_SUPPLIER_QUOTE', "
            "'ERP_SCHEDULED_SYNC', 'PLAYWRIGHT_ERP_CHECK')",
            name="automation_jobs_job_type_check",
        ),
        CheckConstraint(
            "status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'SKIPPED_DUPLICATE', 'FAILED')",
            name="automation_jobs_status_check",
        ),
        Index(
            "uq_automation_jobs_active_hash",
            "job_type",
            "file_sha256",
            unique=True,
            postgresql_where=text(
                "file_sha256 IS NOT NULL AND status IN ('QUEUED', 'RUNNING', 'SUCCEEDED')"
            ),
        ),
        Index("idx_automation_jobs_status_created", "status", desc("created_at")),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    job_type: Mapped[str] = mapped_column(String(40), nullable=False)
    watched_file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    file_sha256: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    document_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    case_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("rfq_cases.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="QUEUED",
        server_default=text("'QUEUED'"),
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class SystemSetting(Base):
    """Centralized trade policy and AI configuration key-value store."""

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value_json: Mapped[object] = mapped_column(JSONB_COMPAT, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
