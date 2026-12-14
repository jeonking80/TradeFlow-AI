"""AI Agent execution, immutable resume, and audit history REST router (/api/v1/agent)."""

from __future__ import annotations

import math

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.core.security import get_current_user
from app.db import get_db
from app.models.agent import AgentRun
from app.models.master import User
from app.schemas.agent import (
    AgentRunCreateRequest,
    AgentRunListResponse,
    AgentRunResponse,
    AgentRunResumeRequest,
    AgentRunStatusLiteral,
)
from app.services.agent_service import (
    AgentLlmDriver,
    get_agent_llm_driver,
    resume_agent_run,
    run_agent,
    serialize_agent_run,
)
from app.services.erp_client import ErpClient, get_erp_client
from app.services.extraction_service import DocumentExtractionService, get_extraction_service
from app.services.rag_service import EmbeddingDriver, get_embedding_driver

router = APIRouter(prefix="/agent", tags=["agent"])


@router.post("/runs", response_model=AgentRunResponse)
def create_agent_run(
    payload: AgentRunCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
    llm_driver: AgentLlmDriver | None = Depends(get_agent_llm_driver),
    extraction_service: DocumentExtractionService = Depends(get_extraction_service),
    embedding_driver: EmbeddingDriver | None = Depends(get_embedding_driver),
) -> AgentRunResponse:
    """Start a new DB-state-driven AI Agent execution run."""
    run = run_agent(
        db,
        case_id=payload.case_id,
        user_prompt=payload.user_prompt,
        trigger_source=payload.trigger_source,
        current_user=current_user,
        erp_client=erp_client,
        llm_driver=llm_driver,
        extraction_service=extraction_service,
        embedding_driver=embedding_driver,
    )
    return serialize_agent_run(db, run)


@router.post("/runs/{agent_run_id}/resume", response_model=AgentRunResponse)
def resume_existing_agent_run(
    agent_run_id: int,
    payload: AgentRunResumeRequest | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
    llm_driver: AgentLlmDriver | None = Depends(get_agent_llm_driver),
    extraction_service: DocumentExtractionService = Depends(get_extraction_service),
    embedding_driver: EmbeddingDriver | None = Depends(get_embedding_driver),
) -> AgentRunResponse:
    """Immutably resume a prior run as a NEW AgentRun linked via resumed_from_run_id."""
    effective_payload = payload or AgentRunResumeRequest()
    run = resume_agent_run(
        db,
        orig_run_id=agent_run_id,
        user_prompt=effective_payload.user_prompt,
        trigger_source=effective_payload.trigger_source,
        current_user=current_user,
        erp_client=erp_client,
        llm_driver=llm_driver,
        extraction_service=extraction_service,
        embedding_driver=embedding_driver,
    )
    return serialize_agent_run(db, run)


@router.get("/runs", response_model=AgentRunListResponse)
def list_agent_runs(
    case_id: int | None = Query(default=None, ge=1),
    run_status: AgentRunStatusLiteral | None = Query(default=None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AgentRunListResponse:
    """List paginated AI Agent execution history with tool call logs."""
    stmt = select(AgentRun)
    if case_id is not None:
        stmt = stmt.where(AgentRun.case_id == case_id)
    if run_status is not None:
        stmt = stmt.where(AgentRun.run_status == run_status)

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    runs = list(
        db.execute(
            stmt.order_by(AgentRun.started_at.desc(), AgentRun.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return AgentRunListResponse(
        items=[serialize_agent_run(db, run) for run in runs],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/runs/{agent_run_id}", response_model=AgentRunResponse)
def get_agent_run_detail(
    agent_run_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AgentRunResponse:
    """Retrieve one AI Agent run with full step-by-step tool call audit logs."""
    run = db.execute(select(AgentRun).where(AgentRun.id == agent_run_id)).scalar_one_or_none()
    if run is None:
        raise NotFoundError(
            f"Agent run {agent_run_id} was not found.",
            details={"agent_run_id": agent_run_id},
        )
    return serialize_agent_run(db, run)
