"""Pydantic v2 request and response schemas for RAG internal knowledge endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

KnowledgeCategoryLiteral = Literal[
    "SALES_POLICY",
    "QUOTATION_GUIDE",
    "PRODUCT_CATALOG",
    "CUSTOMER_GUIDE",
    "TRADE_MANUAL",
    "OTHER",
]

KnowledgeConfidentialityLiteral = Literal["PUBLIC", "INTERNAL", "RESTRICTED"]

KnowledgeIndexStatusLiteral = Literal["PENDING", "INDEXED", "FAILED"]

RagAuditSourceLiteral = Literal["KNOWLEDGE_API", "AGENT_TOOL"]


class KnowledgeQueryRequest(BaseModel):
    """Natural-language RAG question request against indexed internal knowledge documents."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        ...,
        min_length=2,
        max_length=2000,
        description="Natural-language question against internal policies, guides, and catalogs.",
    )
    top_k: int | None = Field(
        default=None,
        ge=1,
        le=20,
        description=(
            "Optional override for candidate chunk count (defaults to system rag_top_k)."
        ),
    )
    category: KnowledgeCategoryLiteral | None = Field(
        default=None,
        description="Optional knowledge category filter.",
    )

    @field_validator("question")
    @classmethod
    def validate_non_blank_question(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("question must contain at least 2 non-whitespace characters.")
        return cleaned


class KnowledgeDocumentResponse(BaseModel):
    """Serialized metadata for one indexed internal knowledge PDF."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    knowledge_doc_id: int
    title: str
    category: KnowledgeCategoryLiteral
    confidentiality_level: str = "INTERNAL"
    original_filename: str
    file_sha256: str
    page_count: int | None = None
    chunk_count: int
    index_status: KnowledgeIndexStatusLiteral
    error_message: str | None = None
    uploaded_by: int | None = None
    created_at: datetime
    updated_at: datetime


class KnowledgeDocumentListResponse(BaseModel):
    """Paginated list of registered internal knowledge documents."""

    items: list[KnowledgeDocumentResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class KnowledgeDeleteResponse(BaseModel):
    """Confirmation payload after deleting a knowledge document and its vector chunks."""

    deleted: bool
    knowledge_doc_id: int


class KnowledgeCitation(BaseModel):
    """Source citation referencing an exact document and page retrieved by cosine search."""

    knowledge_doc_id: int
    document_title: str
    document_name: str
    category: str
    page_number: int
    chunk_index: int
    similarity_score: float
    excerpt: str


class KnowledgeQueryResponse(BaseModel):
    """Grounded RAG answer response with strict hallucination-blocking metadata."""

    question: str
    answer: str
    has_sufficient_evidence: bool
    citations: list[KnowledgeCitation]
    applied_threshold: float
    top_similarity: float | None = None
    closest_document_title: str | None = None
    closest_document_name: str | None = None


class RagQueryAuditLogItem(BaseModel):
    """Single audited RAG query entry with PII-masked question and citation metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int | None = None
    source: RagAuditSourceLiteral
    masked_question: str
    category_filter: str | None = None
    applied_threshold: float
    top_similarity: float | None = None
    has_sufficient_evidence: bool
    citation_count: int
    cited_documents_json: list[dict[str, Any]]
    pii_redaction_count: int
    created_at: datetime


class RagQueryAuditLogListResponse(BaseModel):
    """Paginated list of RAG query audit logs (MANAGER only)."""

    items: list[RagQueryAuditLogItem]
    total: int
    page: int
    page_size: int
    total_pages: int


