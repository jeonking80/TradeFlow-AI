"""RAG internal knowledge document management and grounded QA router (/api/v1/knowledge)."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import get_current_user, require_manager
from app.db import get_db
from app.models.master import User
from app.models.operations import KnowledgeDocument, RagQueryAuditLog
from app.schemas.knowledge import (
    KnowledgeCategoryLiteral,
    KnowledgeDeleteResponse,
    KnowledgeDocumentListResponse,
    KnowledgeDocumentResponse,
    KnowledgeIndexStatusLiteral,
    KnowledgeQueryRequest,
    KnowledgeQueryResponse,
    RagAuditSourceLiteral,
    RagQueryAuditLogItem,
    RagQueryAuditLogListResponse,
)
from app.services.rag_service import (
    EmbeddingDriver,
    RagAnswerDriver,
    delete_knowledge_document,
    get_embedding_driver,
    get_rag_answer_driver,
    index_knowledge_pdf_bytes,
    query_knowledge,
    read_knowledge_pdf_upload,
    serialize_knowledge_document,
    validate_confidentiality_level,
)

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


@router.post(
    "/documents",
    response_model=KnowledgeDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_knowledge_document(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    category: str = Form(default="OTHER"),
    confidentiality_level: str = Form(default="INTERNAL"),
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
    embedding_driver: EmbeddingDriver | None = Depends(get_embedding_driver),
) -> KnowledgeDocumentResponse:
    """Upload, chunk per page, embed (768d), and index an internal knowledge PDF (MANAGER only)."""
    # S3: Reject RESTRICTED or invalid confidentiality_level BEFORE reading file or embedding
    validated_level = validate_confidentiality_level(confidentiality_level)
    validated = await read_knowledge_pdf_upload(file)
    doc = index_knowledge_pdf_bytes(
        db,
        content=validated.content,
        original_filename=validated.original_filename,
        disk_safe_filename=validated.disk_safe_filename,
        file_sha256=validated.file_sha256,
        title=title,
        category=category,
        confidentiality_level=validated_level,
        uploaded_by=current_user,
        embedding_driver=embedding_driver,
    )
    return serialize_knowledge_document(doc)


@router.get("/documents", response_model=KnowledgeDocumentListResponse)
def list_knowledge_documents(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    category: KnowledgeCategoryLiteral | None = Query(default=None),
    index_status: KnowledgeIndexStatusLiteral | None = Query(default=None),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KnowledgeDocumentListResponse:
    """List paginated registered internal knowledge documents with chunk counts and index status."""
    stmt = select(KnowledgeDocument)
    if category is not None:
        stmt = stmt.where(KnowledgeDocument.category == category)
    if index_status is not None:
        stmt = stmt.where(KnowledgeDocument.index_status == index_status)

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    docs = list(
        db.execute(
            stmt.order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return KnowledgeDocumentListResponse(
        items=[serialize_knowledge_document(doc) for doc in docs],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.delete(
    "/documents/{knowledge_doc_id}",
    response_model=KnowledgeDeleteResponse,
)
def remove_knowledge_document(
    knowledge_doc_id: int,
    _current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
) -> KnowledgeDeleteResponse:
    """Delete an internal knowledge document and its vector chunks (MANAGER only)."""
    deleted_id = delete_knowledge_document(db, knowledge_doc_id=knowledge_doc_id)
    return KnowledgeDeleteResponse(deleted=True, knowledge_doc_id=deleted_id)


@router.post("/query", response_model=KnowledgeQueryResponse)
def query_knowledge_base(
    payload: KnowledgeQueryRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    embedding_driver: EmbeddingDriver | None = Depends(get_embedding_driver),
    rag_answer_driver: RagAnswerDriver | None = Depends(get_rag_answer_driver),
) -> KnowledgeQueryResponse:
    """Query indexed internal knowledge PDFs with cosine threshold hallucination blocking."""
    return query_knowledge(
        db,
        question=payload.question,
        top_k=payload.top_k,
        category=payload.category,
        user_id=current_user.id,
        embedding_driver=embedding_driver,
        rag_answer_driver=rag_answer_driver,
    )


@router.get("/audit-logs", response_model=RagQueryAuditLogListResponse)
def list_rag_query_audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    source: RagAuditSourceLiteral | None = Query(default=None),
    has_sufficient_evidence: bool | None = Query(default=None),
    _current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
) -> RagQueryAuditLogListResponse:
    """List paginated PII-masked RAG query audit logs (MANAGER only, S4)."""
    stmt = select(RagQueryAuditLog)
    if source is not None:
        stmt = stmt.where(RagQueryAuditLog.source == source)
    if has_sufficient_evidence is not None:
        stmt = stmt.where(RagQueryAuditLog.has_sufficient_evidence.is_(has_sufficient_evidence))

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    rows = list(
        db.execute(
            stmt.order_by(RagQueryAuditLog.created_at.desc(), RagQueryAuditLog.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return RagQueryAuditLogListResponse(
        items=[
            RagQueryAuditLogItem(
                id=row.id,
                user_id=row.user_id,
                source=row.source,  # type: ignore[arg-type]
                masked_question=row.masked_question,
                category_filter=row.category_filter,
                applied_threshold=float(row.applied_threshold),
                top_similarity=(
                    float(row.top_similarity) if row.top_similarity is not None else None
                ),
                has_sufficient_evidence=bool(row.has_sufficient_evidence),
                citation_count=row.citation_count,
                cited_documents_json=list(row.cited_documents_json or []),
                pii_redaction_count=row.pii_redaction_count,
                created_at=row.created_at,
            )
            for row in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )
