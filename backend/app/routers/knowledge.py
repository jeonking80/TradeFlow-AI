"""RAG internal knowledge document management and grounded QA router (/api/v1/knowledge)."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import get_current_user, require_manager
from app.db import get_db
from app.models.master import User
from app.models.operations import KnowledgeDocument
from app.schemas.knowledge import (
    KnowledgeCategoryLiteral,
    KnowledgeDeleteResponse,
    KnowledgeDocumentListResponse,
    KnowledgeDocumentResponse,
    KnowledgeIndexStatusLiteral,
    KnowledgeQueryRequest,
    KnowledgeQueryResponse,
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
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
    embedding_driver: EmbeddingDriver | None = Depends(get_embedding_driver),
) -> KnowledgeDocumentResponse:
    """Upload, chunk per page, embed (768d), and index an internal knowledge PDF (MANAGER only)."""
    validated = await read_knowledge_pdf_upload(file)
    doc = index_knowledge_pdf_bytes(
        db,
        content=validated.content,
        original_filename=validated.original_filename,
        disk_safe_filename=validated.disk_safe_filename,
        file_sha256=validated.file_sha256,
        title=title,
        category=category,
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
    _current_user: User = Depends(get_current_user),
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
        embedding_driver=embedding_driver,
        rag_answer_driver=rag_answer_driver,
    )
