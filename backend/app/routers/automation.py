"""RPA Automation Dropzone Inbox, local folder scan, job history/retry, and rules router."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.core.security import get_current_user, require_manager
from app.db import get_db
from app.models.master import User
from app.schemas.automation import (
    AutomationDropResponse,
    AutomationJobItem,
    AutomationJobListResponse,
    AutomationJobStatus,
    AutomationJobType,
    AutomationRulesPatchRequest,
    AutomationRulesResponse,
    AutomationScanResponse,
    InboxType,
)
from app.services.agent_service import AgentLlmDriver, get_agent_llm_driver
from app.services.automation_service import (
    drop_inbox_upload,
    get_automation_job_detail,
    get_automation_rules,
    list_automation_jobs,
    retry_automation_job,
    scan_local_inbox,
    update_automation_rules,
)
from app.services.erp_client import ErpClient, get_erp_client
from app.services.extraction_service import DocumentExtractionService, get_extraction_service
from app.services.rag_service import EmbeddingDriver, get_embedding_driver

router = APIRouter(prefix="/automation", tags=["automation"])


@router.post("/inbox/drop", response_model=AutomationDropResponse)
async def drop_file_to_inbox(
    response: Response,
    file: UploadFile = File(...),
    inbox_type: InboxType = Form(...),
    case_id: int | None = Form(default=None),
    auto_run_agent: bool | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    extraction_service: DocumentExtractionService = Depends(get_extraction_service),
    erp_client: ErpClient = Depends(get_erp_client),
    llm_driver: AgentLlmDriver | None = Depends(get_agent_llm_driver),
    embedding_driver: EmbeddingDriver | None = Depends(get_embedding_driver),
) -> AutomationDropResponse:
    """Web Dropzone Simulator: SHA-256 deduplicated OCR + extraction + optional Agent pipeline."""
    result = await drop_inbox_upload(
        db,
        file=file,
        inbox_type=inbox_type,
        current_user=current_user,
        case_id=case_id,
        auto_run_agent=auto_run_agent,
        extraction_service=extraction_service,
        erp_client=erp_client,
        llm_driver=llm_driver,
        embedding_driver=embedding_driver,
    )
    if result.status == "SUCCEEDED":
        response.status_code = status.HTTP_201_CREATED
    else:
        response.status_code = status.HTTP_200_OK
    return result


@router.post("/scan-inbox", response_model=AutomationScanResponse)
def trigger_local_inbox_scan(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    extraction_service: DocumentExtractionService = Depends(get_extraction_service),
    erp_client: ErpClient = Depends(get_erp_client),
    llm_driver: AgentLlmDriver | None = Depends(get_agent_llm_driver),
    embedding_driver: EmbeddingDriver | None = Depends(get_embedding_driver),
) -> AutomationScanResponse:
    """Manually scan the local watched inbox folder and process new files."""
    return scan_local_inbox(
        db,
        current_user=current_user,
        extraction_service=extraction_service,
        erp_client=erp_client,
        llm_driver=llm_driver,
        embedding_driver=embedding_driver,
    )


@router.get("/jobs", response_model=AutomationJobListResponse)
def get_automation_jobs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    job_status: AutomationJobStatus | None = Query(default=None, alias="status"),
    job_type: AutomationJobType | None = Query(default=None),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AutomationJobListResponse:
    """List paginated automation execution history with optional status/job_type filters."""
    return list_automation_jobs(
        db,
        page=page,
        page_size=page_size,
        status_filter=job_status,
        job_type_filter=job_type,
    )


@router.get("/jobs/{job_id}", response_model=AutomationJobItem)
def get_automation_job(
    job_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AutomationJobItem:
    """Fetch execution details and result summary for a single automation job."""
    return get_automation_job_detail(db, job_id=job_id)


@router.post("/jobs/{job_id}/retry", response_model=AutomationDropResponse)
def retry_failed_job(
    job_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    extraction_service: DocumentExtractionService = Depends(get_extraction_service),
    erp_client: ErpClient = Depends(get_erp_client),
    llm_driver: AgentLlmDriver | None = Depends(get_agent_llm_driver),
    embedding_driver: EmbeddingDriver | None = Depends(get_embedding_driver),
) -> AutomationDropResponse:
    """Re-execute a FAILED automation job from its stored inbox file."""
    return retry_automation_job(
        db,
        job_id=job_id,
        current_user=current_user,
        extraction_service=extraction_service,
        erp_client=erp_client,
        llm_driver=llm_driver,
        embedding_driver=embedding_driver,
    )


@router.get("/rules", response_model=AutomationRulesResponse)
def read_automation_rules(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AutomationRulesResponse:
    """Read current automation watcher and SHA-256 deduplication rules."""
    return get_automation_rules(db)


@router.patch("/rules", response_model=AutomationRulesResponse)
def patch_automation_rules(
    payload: AutomationRulesPatchRequest,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
) -> AutomationRulesResponse:
    """Update automation watcher rules (MANAGER only)."""
    return update_automation_rules(db, payload, current_user=current_user)
