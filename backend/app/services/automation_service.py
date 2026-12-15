"""Automation Dropzone Inbox, SHA-256 deduplication, local folder scan, retry, and rules service."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import mimetypes
import shutil
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.errors import (
    AppError,
    ConflictError,
    ForbiddenError,
    LlmUnavailableError,
    NotFoundError,
    ValidationError,
)
from app.models.cases import Document, RfqCase, RfqCaseItem
from app.models.enums import DocumentType
from app.models.master import ProductCache, ProductTradeMeta, User
from app.models.operations import AutomationJob, SystemSetting
from app.models.procurement import SupplierQuote, SupplierQuoteItem
from app.routers.documents import (
    _assert_case_allows_document_mutation,
    _create_case_from_extracted_rfq,
    _match_product_by_part_number,
    _resolve_case_no_map,
    _resolve_supplier_identity,
)
from app.schemas.automation import (
    AutomationDropResponse,
    AutomationJobItem,
    AutomationJobListResponse,
    AutomationJobStatus,
    AutomationRulesPatchRequest,
    AutomationRulesResponse,
    AutomationScanResponse,
    InboxType,
)
from app.schemas.documents import SupplierQuoteConfirmedData
from app.services.agent_service import AgentLlmDriver, run_agent
from app.services.comparison_service import compare_supplier_quotes
from app.services.erp_client import ErpClient
from app.services.extraction_service import (
    DocumentAnalysisResult,
    DocumentExtractionService,
    GeminiStructuredExtractor,
    detect_prompt_injection,
    normalize_country,
    sanitize_text,
)
from app.services.ocr_service import (
    extract_text_from_file,
    read_and_hash_upload_file,
    sanitize_filename,
)
from app.services.rag_service import EmbeddingDriver

logger = logging.getLogger(__name__)

AUTOMATION_ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".tiff", ".tif", ".xlsx", ".txt"}
)
ACTIVE_JOB_STATUSES: tuple[str, ...] = ("QUEUED", "RUNNING", "SUCCEEDED")
AUTOMATION_RULES_SETTING_KEY = "automation_rules"
DUPLICATE_SKIPPED_MESSAGE = "동일한 해시의 문서가 이미 처리되어 중복 실행을 건너뛰었습니다."
STREAM_CHUNK_BYTES = 256 * 1024
DECIMAL_2 = Decimal("0.01")

INBOX_TYPE_TO_JOB_TYPE: dict[str, str] = {
    "CUSTOMER_RFQ": "WATCH_CUSTOMER_RFQ",
    "SUPPLIER_QUOTE": "WATCH_SUPPLIER_QUOTE",
}
JOB_TYPE_TO_INBOX_TYPE: dict[str, InboxType] = {
    "WATCH_CUSTOMER_RFQ": "CUSTOMER_RFQ",
    "WATCH_SUPPLIER_QUOTE": "SUPPLIER_QUOTE",
}

DEFAULT_AUTOMATION_RULES: dict[str, Any] = {
    "enabled": True,
    "auto_run_agent": True,
    "deduplicate_by_sha256": True,
    "watch_customer_rfq": True,
    "watch_supplier_quote": True,
    "inbox_directory": "inbox",
}


def validate_automation_filename(
    filename: str | None,
    mime_type: str | None = None,
) -> tuple[str, str, str]:
    """Validate filename & allowed automation extensions BEFORE reading bytes."""
    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in AUTOMATION_ALLOWED_EXTENSIONS:
        raise AppError(
            f"Unsupported automation inbox file type '{ext or 'unknown'}'. "
            f"Allowed extensions: {', '.join(sorted(AUTOMATION_ALLOWED_EXTENSIONS))}.",
            code="UNSUPPORTED_FILE_TYPE",
            status_code=422,
            details={
                "filename": safe_name,
                "extension": ext,
                "allowed_extensions": sorted(AUTOMATION_ALLOWED_EXTENSIONS),
            },
        )

    resolved_mime = (mime_type or "").strip()
    if not resolved_mime or resolved_mime == "application/octet-stream":
        guessed, _ = mimetypes.guess_type(safe_name)
        resolved_mime = guessed or "application/octet-stream"

    return safe_name, ext, resolved_mime


def _display_original_filename(raw_filename: str | None, fallback_safe: str) -> str:
    cleaned = (raw_filename or fallback_safe).replace("\\", "/").rsplit("/", 1)[-1].strip()
    return (cleaned or fallback_safe)[:255]


def _read_and_hash_disk_file(
    file_path: Path,
    *,
    safe_name: str,
    settings: Settings | None = None,
) -> tuple[bytes, str, int]:
    """Stream-read a local file in 256 KiB chunks with max size guard & single-pass SHA-256."""
    cfg = settings or get_settings()
    max_bytes = cfg.max_upload_bytes
    hasher = hashlib.sha256()
    chunks: list[bytes] = []
    total_bytes = 0

    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(STREAM_CHUNK_BYTES)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise AppError(
                    f"File exceeds the maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
                    code="FILE_TOO_LARGE",
                    status_code=413,
                    details={
                        "filename": safe_name,
                        "file_size_bytes": total_bytes,
                        "max_upload_bytes": max_bytes,
                    },
                )
            hasher.update(chunk)
            chunks.append(chunk)

    if total_bytes == 0:
        raise AppError(
            "Uploaded file is empty.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"filename": safe_name, "file_size_bytes": 0},
        )

    return b"".join(chunks), hasher.hexdigest().lower(), total_bytes


def _ensure_inside_storage_root(path: Path, *, settings: Settings | None = None) -> Path:
    """Ensure a resolved path resides strictly inside `settings.resolved_storage_dir`."""
    cfg = settings or get_settings()
    storage_root = cfg.resolved_storage_dir.resolve()
    resolved = path.resolve()
    if not resolved.is_relative_to(storage_root):
        raise ForbiddenError(
            "File path is outside the allowed storage root.",
            code="FORBIDDEN",
            details={"path": path.name},
        )
    return resolved


def _resolve_inbox_dir(
    *,
    settings: Settings | None = None,
    rules: AutomationRulesResponse | None = None,
) -> Path:
    """Resolve the safe inbox directory strictly inside `settings.resolved_storage_dir`."""
    cfg = settings or get_settings()
    storage_root = cfg.resolved_storage_dir.resolve()
    configured = (rules.inbox_directory if rules is not None else "inbox").strip()
    if not configured:
        configured = "inbox"

    candidate = Path(configured)
    if candidate.is_absolute():
        resolved = candidate.resolve()
        if not resolved.is_relative_to(storage_root):
            resolved = (storage_root / "inbox").resolve()
    else:
        resolved = (storage_root / configured).resolve()
        if not resolved.is_relative_to(storage_root):
            resolved = (storage_root / "inbox").resolve()

    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def _resolve_dropzone_dir(*, settings: Settings | None = None) -> Path:
    """Resolve the dedicated web dropzone storage directory separate from watched inbox/."""
    cfg = settings or get_settings()
    storage_root = cfg.resolved_storage_dir.resolve()
    dropzone_dir = (storage_root / "dropzone").resolve()
    dropzone_dir.mkdir(parents=True, exist_ok=True)
    return dropzone_dir


def _move_scanned_file(
    src_path: Path,
    dest_dir: Path,
    *,
    settings: Settings | None = None,
) -> Path:
    """Safely move a scanned inbox file to processed/ or failed/ with collision suffixing."""
    cfg = settings or get_settings()
    safe_src = _ensure_inside_storage_root(src_path, settings=cfg)
    safe_dest_dir = _ensure_inside_storage_root(dest_dir, settings=cfg)
    safe_dest_dir.mkdir(parents=True, exist_ok=True)

    candidate = (safe_dest_dir / safe_src.name).resolve()
    while candidate.exists():
        candidate = (
            safe_dest_dir / f"{safe_src.stem}_{uuid4().hex[:8]}{safe_src.suffix}"
        ).resolve()
    _ensure_inside_storage_root(candidate, settings=cfg)
    shutil.move(str(safe_src), str(candidate))
    return candidate


def _sanitize_error_message(exc: Exception) -> str:
    """Produce a bounded, safe error summary without exposing stack traces or secrets."""
    if isinstance(exc, AppError):
        raw = f"[{exc.code}] {exc.message}"
    else:
        raw = f"[{type(exc).__name__}] {exc}"
    cleaned = sanitize_text(raw, max_length=500)
    return cleaned or "Automation processing failed."


def _parse_result_summary(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
        return {"value": parsed}
    except (ValueError, TypeError):
        return {"summary": raw}


def _extract_job_file_name(
    job: AutomationJob,
    summary_dict: dict[str, Any] | None,
) -> str | None:
    if isinstance(summary_dict, dict):
        raw_name = summary_dict.get("file_name")
        if isinstance(raw_name, str) and raw_name.strip():
            return raw_name.strip()
    if job.watched_file_path:
        base = Path(job.watched_file_path).name
        if job.file_sha256 and base.startswith(f"{job.file_sha256[:16]}_"):
            return base[17:]
        return base
    return None


def serialize_automation_job(
    job: AutomationJob,
    *,
    case_no: str | None = None,
) -> AutomationJobItem:
    """Serialize one AutomationJob ORM row into the canonical API DTO."""
    summary_dict = _parse_result_summary(job.result_summary)
    status_val: AutomationJobStatus = job.status  # type: ignore[assignment]
    return AutomationJobItem(
        id=job.id,
        job_id=job.id,
        job_type=job.job_type,
        watched_file_path=job.watched_file_path,
        file_name=_extract_job_file_name(job, summary_dict),
        file_sha256=job.file_sha256,
        document_id=job.document_id,
        case_id=job.case_id,
        case_no=case_no,
        status=status_val,
        attempt_count=max(1, job.attempt_count or 1),
        error_message=job.error_message,
        result_summary_json=summary_dict,
        started_at=job.started_at,
        finished_at=job.finished_at,
        created_at=job.created_at,
    )


# ---------------------------------------------------------------------------
# Automation Rules (stored under system_settings.key = "automation_rules")
# ---------------------------------------------------------------------------


def get_automation_rules(db: Session) -> AutomationRulesResponse:
    """Load automation rules from system_settings, merging with canonical defaults."""
    row = db.execute(
        select(SystemSetting).where(SystemSetting.key == AUTOMATION_RULES_SETTING_KEY)
    ).scalar_one_or_none()

    merged = dict(DEFAULT_AUTOMATION_RULES)
    if row is not None and isinstance(row.value_json, dict):
        for key, default_val in DEFAULT_AUTOMATION_RULES.items():
            if key in row.value_json:
                raw_val = row.value_json[key]
                if isinstance(default_val, bool):
                    if isinstance(raw_val, bool):
                        merged[key] = raw_val
                elif isinstance(raw_val, str) and raw_val.strip():
                    merged[key] = raw_val.strip()

    return AutomationRulesResponse(**merged)


def update_automation_rules(
    db: Session,
    payload: AutomationRulesPatchRequest,
    *,
    current_user: User,
) -> AutomationRulesResponse:
    """Partially update automation rules stored in system_settings (MANAGER only)."""
    current = get_automation_rules(db).model_dump()
    updated_any = False

    for field_name in payload.model_fields_set:
        value = getattr(payload, field_name)
        if value is None:
            continue
        current[field_name] = value
        updated_any = True

    if updated_any:
        now_utc = datetime.now(UTC)
        row = db.execute(
            select(SystemSetting).where(SystemSetting.key == AUTOMATION_RULES_SETTING_KEY)
        ).scalar_one_or_none()
        if row is None:
            row = SystemSetting(
                key=AUTOMATION_RULES_SETTING_KEY,
                value_json=current,
                description="Automation dropzone inbox and folder watcher rules",
                updated_by=current_user.id,
                updated_at=now_utc,
            )
        else:
            row.value_json = current
            row.updated_by = current_user.id
            row.updated_at = now_utc
        db.add(row)
        db.commit()

    return AutomationRulesResponse(**current)


# ---------------------------------------------------------------------------
# Extraction / Agent Capability Helpers
# ---------------------------------------------------------------------------


def _has_extraction_capability(
    extraction_service: DocumentExtractionService | None,
    *,
    settings: Settings | None = None,
) -> bool:
    """Return True if a test extractor is injected or GEMINI_API_KEY is configured."""
    if extraction_service is None:
        return False
    extractor = getattr(extraction_service, "extractor", None)
    if isinstance(extractor, GeminiStructuredExtractor):
        if getattr(extractor, "_client", None) is not None:
            return True
        api_key = getattr(extractor, "_api_key", None)
        if isinstance(api_key, str) and api_key.strip():
            return True
        cfg = settings or get_settings()
        return bool(cfg.gemini_api_key and cfg.gemini_api_key.strip())
    return True


def _has_agent_capability(
    llm_driver: AgentLlmDriver | None,
    *,
    settings: Settings | None = None,
) -> bool:
    """Return True if an AgentLlmDriver is injected or GEMINI_API_KEY is configured."""
    if llm_driver is not None:
        return True
    cfg = settings or get_settings()
    return bool(cfg.gemini_api_key and cfg.gemini_api_key.strip())


def _build_ocr_only_fallback_analysis(
    *,
    inbox_type: InboxType,
    raw_text: str,
) -> DocumentAnalysisResult:
    missing = (
        ["customer_name", "items"]
        if inbox_type == "CUSTOMER_RFQ"
        else ["supplier_name", "items"]
    )
    return DocumentAnalysisResult(
        extracted_data={},
        uncertain_fields=[
            {
                "field": "extraction",
                "reason": "Structured LLM extraction skipped (GEMINI_API_KEY not configured); "
                "OCR text captured for manual review.",
            }
        ],
        missing_fields=missing,
        is_uncertain=True,
        requires_manual_surcharge=False,
        injection_warning=detect_prompt_injection(raw_text),
    )


def _try_create_supplier_quote_from_extraction(
    *,
    db: Session,
    linked_case: RfqCase,
    document: Document,
    extracted_data: dict[str, Any],
    erp_client: ErpClient | None,
) -> dict[str, Any] | None:
    """Best-effort supplier quote & deterministic comparison creation inside a savepoint."""
    if not extracted_data or not isinstance(extracted_data.get("items"), list):
        return None
    supplier_name = extracted_data.get("supplier_name")
    if not isinstance(supplier_name, str) or not supplier_name.strip():
        return None

    # Normalize extracted items into SupplierQuoteConfirmedData-compatible dicts
    raw_items = extracted_data.get("items") or []
    candidate_items: list[dict[str, Any]] = []
    for idx, raw_item in enumerate(raw_items, start=1):
        if not isinstance(raw_item, dict):
            continue
        qty = raw_item.get("quantity")
        unit_price_raw = raw_item.get("unit_price")
        if not isinstance(qty, int) or qty <= 0 or unit_price_raw is None:
            continue
        try:
            unit_price_dec = Decimal(str(unit_price_raw).strip())
        except (InvalidOperation, ValueError):
            continue
        if not unit_price_dec.is_finite() or unit_price_dec <= Decimal("0"):
            continue

        line_no = raw_item.get("line_no")
        if not isinstance(line_no, int) or line_no < 1:
            line_no = idx
        candidate_items.append(
            {
                "line_no": line_no,
                "raw_description": (
                    raw_item.get("raw_description")
                    or raw_item.get("extracted_part_number")
                    or f"Item {line_no}"
                ),
                "extracted_part_number": raw_item.get("extracted_part_number"),
                "quantity": qty,
                "unit_price": f"{unit_price_dec.quantize(DECIMAL_2, rounding=ROUND_HALF_UP):.2f}",
                "quoted_origin": raw_item.get("quoted_origin"),
                "lead_time_days": raw_item.get("lead_time_days"),
                "notes": raw_item.get("notes"),
            }
        )

    if not candidate_items:
        return None

    candidate_payload = {
        "supplier_name": supplier_name,
        "erp_supplier_id": extracted_data.get("erp_supplier_id"),
        "erp_supplier_code": extracted_data.get("erp_supplier_code"),
        "lead_time_days": extracted_data.get("lead_time_days"),
        "lead_time_text": extracted_data.get("lead_time_text"),
        "valid_until": extracted_data.get("valid_until"),
        "items": candidate_items,
    }

    try:
        confirmed_sq = SupplierQuoteConfirmedData.model_validate(candidate_payload)
    except Exception:
        return None

    case_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == linked_case.id)
            .order_by(RfqCaseItem.line_no.asc())
        ).scalars()
    )
    if not case_items:
        return None

    try:
        with db.begin_nested():
            erp_supplier_id, erp_supplier_code, resolved_supplier_name = (
                _resolve_supplier_identity(
                    db,
                    requested_code=confirmed_sq.erp_supplier_code,
                    confirmed=confirmed_sq,
                    erp_client=erp_client,
                )
            )

            case_item_by_line = {ci.line_no: ci for ci in case_items}
            prod_ids = {
                ci.product_cache_id for ci in case_items if ci.product_cache_id is not None
            }
            prod_map: dict[int, ProductCache] = {}
            if prod_ids:
                for prod in db.execute(
                    select(ProductCache).where(ProductCache.id.in_(prod_ids))
                ).scalars():
                    prod_map[prod.id] = prod

            case_item_by_part: dict[str, RfqCaseItem] = {}
            for ci in case_items:
                if ci.raw_part_number:
                    case_item_by_part[ci.raw_part_number.strip().upper()] = ci
                if ci.product_cache_id and ci.product_cache_id in prod_map:
                    case_item_by_part[
                        prod_map[ci.product_cache_id].part_number.strip().upper()
                    ] = ci

            supplier_quote = SupplierQuote(
                case_id=linked_case.id,
                document_id=document.id,
                erp_supplier_id=erp_supplier_id,
                erp_supplier_code=erp_supplier_code,
                supplier_name=resolved_supplier_name,
                currency="USD",
                total_amount=Decimal("0.00"),
                lead_time_days=confirmed_sq.lead_time_days,
                lead_time_text=confirmed_sq.lead_time_text,
                valid_until=confirmed_sq.valid_until,
            )
            db.add(supplier_quote)
            db.flush()

            total_amount = Decimal("0.00")
            has_origin_mismatch = False
            matched_case_item_ids: set[int] = set()

            for sq_item in confirmed_sq.items:
                part_no_clean = (sq_item.extracted_part_number or "").strip()
                target_ci = (
                    case_item_by_part.get(part_no_clean.upper())
                    if part_no_clean
                    else case_item_by_line.get(sq_item.line_no)
                )
                if target_ci is None or target_ci.id in matched_case_item_ids:
                    raise ValidationError("Unable to match supplier quote line item cleanly.")
                matched_case_item_ids.add(target_ci.id)

                product_cache_id = target_ci.product_cache_id
                if product_cache_id is None and sq_item.extracted_part_number:
                    matched_prod = _match_product_by_part_number(
                        db, sq_item.extracted_part_number
                    )
                    if matched_prod is not None:
                        product_cache_id = matched_prod.id

                origin_mismatch = False
                if product_cache_id is not None and sq_item.quoted_origin:
                    trade_meta = db.execute(
                        select(ProductTradeMeta).where(
                            ProductTradeMeta.product_cache_id == product_cache_id
                        )
                    ).scalar_one_or_none()
                    if trade_meta is not None and trade_meta.origin_country:
                        quoted_norm = normalize_country(sq_item.quoted_origin)
                        master_norm = normalize_country(trade_meta.origin_country)
                        origin_mismatch = bool(
                            quoted_norm and master_norm and quoted_norm != master_norm
                        )
                if origin_mismatch:
                    has_origin_mismatch = True

                unit_price = sq_item.unit_price.quantize(DECIMAL_2, rounding=ROUND_HALF_UP)
                line_total = (unit_price * Decimal(sq_item.quantity)).quantize(
                    DECIMAL_2, rounding=ROUND_HALF_UP
                )
                total_amount = (total_amount + line_total).quantize(
                    DECIMAL_2, rounding=ROUND_HALF_UP
                )

                db.add(
                    SupplierQuoteItem(
                        supplier_quote_id=supplier_quote.id,
                        case_item_id=target_ci.id,
                        product_cache_id=product_cache_id,
                        quantity=sq_item.quantity,
                        unit_price=unit_price,
                        line_total=line_total,
                        quoted_origin=sq_item.quoted_origin,
                        origin_mismatch_flag=origin_mismatch,
                        lead_time_days=sq_item.lead_time_days or confirmed_sq.lead_time_days,
                        notes=sq_item.notes,
                    )
                )

            procurement_ids = {
                ci.id for ci in case_items if ci.fulfillment_source == "PROCUREMENT"
            }
            required_ids = procurement_ids or {ci.id for ci in case_items}
            supplier_quote.total_amount = total_amount
            supplier_quote.has_origin_mismatch = has_origin_mismatch
            supplier_quote.is_complete_quote = required_ids.issubset(matched_case_item_ids)
            db.add(supplier_quote)
            db.flush()

            comparison = compare_supplier_quotes(db, linked_case.id)
            return {
                "supplier_quote_id": supplier_quote.id,
                "erp_supplier_code": erp_supplier_code,
                "supplier_name": resolved_supplier_name,
                "total_amount": f"{total_amount:.2f}",
                "recommended_quote_id": comparison.get("recommended_quote_id"),
                "has_origin_mismatch": has_origin_mismatch,
            }
    except AppError as exc:
        logger.info(
            "Automated SUPPLIER_QUOTE entity creation deferred to human review (%s): %s",
            exc.code,
            exc.message,
        )
        return None
    except Exception as exc:
        logger.warning(
            "Automated SUPPLIER_QUOTE entity creation skipped (%s); document kept for review.",
            type(exc).__name__,
        )
        return None


# ---------------------------------------------------------------------------
# Duplicate Guard Helper
# ---------------------------------------------------------------------------


def _find_duplicate_active_record(
    db: Session,
    *,
    job_type: str,
    file_sha256: str,
    exclude_job_id: int | None = None,
) -> tuple[AutomationJob | None, Document | None]:
    """Check active AutomationJob (QUEUED/RUNNING/SUCCEEDED) and existing Document by SHA-256."""
    job_stmt = select(AutomationJob).where(
        AutomationJob.job_type == job_type,
        AutomationJob.file_sha256 == file_sha256,
        AutomationJob.status.in_(ACTIVE_JOB_STATUSES),
    )
    if exclude_job_id is not None:
        job_stmt = job_stmt.where(AutomationJob.id != exclude_job_id)
    existing_job = db.execute(
        job_stmt.order_by(AutomationJob.id.asc()).limit(1)
    ).scalar_one_or_none()

    existing_doc = db.execute(
        select(Document).where(Document.file_sha256 == file_sha256).limit(1)
    ).scalar_one_or_none()
    return existing_job, existing_doc


def _record_duplicate_skip(
    db: Session,
    *,
    job_type: str,
    watched_file_path: str | None,
    file_name: str,
    file_sha256: str,
    existing_job: AutomationJob | None,
    existing_doc: Document | None,
    retry_job: AutomationJob | None = None,
) -> AutomationDropResponse:
    """Persist SKIPPED_DUPLICATE audit entry and return HTTP 200 duplicate payload."""
    now_utc = datetime.now(UTC)
    existing_document_id = (
        existing_job.document_id
        if existing_job is not None and existing_job.document_id is not None
        else (existing_doc.id if existing_doc is not None else None)
    )
    existing_case_id = (
        existing_job.case_id
        if existing_job is not None and existing_job.case_id is not None
        else (existing_doc.case_id if existing_doc is not None else None)
    )

    summary_payload: dict[str, Any] = {
        "file_name": file_name,
        "duplicate_of_job_id": existing_job.id if existing_job is not None else None,
        "existing_document_id": existing_document_id,
        "existing_case_id": existing_case_id,
    }

    if retry_job is not None:
        skip_job = retry_job
        skip_job.watched_file_path = watched_file_path or skip_job.watched_file_path
        skip_job.file_sha256 = file_sha256
        skip_job.document_id = existing_document_id
        skip_job.case_id = existing_case_id
        skip_job.status = "SKIPPED_DUPLICATE"
        skip_job.error_message = None
        skip_job.result_summary = json.dumps(summary_payload, ensure_ascii=False)
        skip_job.started_at = now_utc
        skip_job.finished_at = now_utc
        db.add(skip_job)
    else:
        skip_job = AutomationJob(
            job_type=job_type,
            watched_file_path=watched_file_path,
            file_sha256=file_sha256,
            document_id=existing_document_id,
            case_id=existing_case_id,
            status="SKIPPED_DUPLICATE",
            attempt_count=1,
            result_summary=json.dumps(summary_payload, ensure_ascii=False),
            started_at=now_utc,
            finished_at=now_utc,
        )
        db.add(skip_job)

    db.commit()
    db.refresh(skip_job)

    case_no = (
        _resolve_case_no_map(db, {existing_case_id}).get(existing_case_id)
        if existing_case_id is not None
        else None
    )
    return AutomationDropResponse(
        job_id=skip_job.id,
        job_type=job_type,
        file_name=file_name,
        file_hash_sha256=file_sha256,
        status="SKIPPED_DUPLICATE",
        document_id=existing_document_id,
        case_id=existing_case_id,
        case_no=case_no,
        existing_document_id=existing_document_id,
        existing_case_id=existing_case_id,
        agent_run_id=None,
        message=DUPLICATE_SKIPPED_MESSAGE,
    )


# ---------------------------------------------------------------------------
# Core Pipeline: process_inbox_file / drop / scan / retry
# ---------------------------------------------------------------------------


def process_inbox_file(
    db: Session,
    *,
    inbox_type: InboxType,
    original_filename: str | None,
    content: bytes,
    file_sha256: str,
    mime_type: str | None,
    current_user: User,
    case_id: int | None = None,
    auto_run_agent: bool | None = None,
    source_path: Path | None = None,
    retry_job: AutomationJob | None = None,
    extraction_service: DocumentExtractionService | None = None,
    erp_client: ErpClient | None = None,
    llm_driver: AgentLlmDriver | None = None,
    embedding_driver: EmbeddingDriver | None = None,
    settings: Settings | None = None,
) -> AutomationDropResponse:
    """Execute SHA-256 deduplicated inbox file pipeline: OCR -> Extraction -> Entity -> Agent."""
    cfg = settings or get_settings()
    job_type = INBOX_TYPE_TO_JOB_TYPE[inbox_type]
    safe_name, _ext, resolved_mime = validate_automation_filename(original_filename, mime_type)
    display_name = _display_original_filename(original_filename, safe_name)

    if inbox_type == "SUPPLIER_QUOTE" and case_id is None:
        raise AppError(
            "case_id is required when inbox_type is SUPPLIER_QUOTE.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"field": "case_id", "inbox_type": inbox_type},
        )

    linked_case: RfqCase | None = None
    if case_id is not None:
        linked_case = db.execute(select(RfqCase).where(RfqCase.id == case_id)).scalar_one_or_none()
        if linked_case is None:
            raise NotFoundError(
                f"RFQ case {case_id} was not found.",
                details={"case_id": case_id},
            )
        _assert_case_allows_document_mutation(linked_case, action="AUTOMATION_INBOX_DROP")

    rules = get_automation_rules(db)

    # Determine watched_file_path cleanly inside resolved_storage_dir
    if source_path is not None:
        stored_path = _ensure_inside_storage_root(source_path, settings=cfg)
    else:
        dropzone_dir = _resolve_dropzone_dir(settings=cfg)
        stored_path = (dropzone_dir / f"{file_sha256[:16]}_{safe_name}").resolve()
        _ensure_inside_storage_root(stored_path, settings=cfg)

    # SHA-256 Duplicate Guard (active jobs + unique documents table guard)
    existing_job, existing_doc = _find_duplicate_active_record(
        db,
        job_type=job_type,
        file_sha256=file_sha256,
        exclude_job_id=retry_job.id if retry_job is not None else None,
    )
    if (rules.deduplicate_by_sha256 and existing_job is not None) or existing_doc is not None:
        return _record_duplicate_skip(
            db,
            job_type=job_type,
            watched_file_path=str(stored_path),
            file_name=display_name,
            file_sha256=file_sha256,
            existing_job=existing_job,
            existing_doc=existing_doc,
            retry_job=retry_job,
        )

    # Persist uploaded bytes safely when coming from Dropzone (not already on disk)
    if source_path is None:
        stored_path.parent.mkdir(parents=True, exist_ok=True)
        stored_path.write_bytes(content)

    now_utc = datetime.now(UTC)
    if retry_job is not None:
        job = retry_job
        job.watched_file_path = str(stored_path)
        job.file_sha256 = file_sha256
        job.case_id = linked_case.id if linked_case is not None else job.case_id
        job.status = "RUNNING"
        job.attempt_count = int(job.attempt_count or 1) + 1
        job.error_message = None
        job.started_at = now_utc
        job.finished_at = None
        db.add(job)
    else:
        job = AutomationJob(
            job_type=job_type,
            watched_file_path=str(stored_path),
            file_sha256=file_sha256,
            case_id=linked_case.id if linked_case is not None else None,
            status="RUNNING",
            attempt_count=1,
            started_at=now_utc,
        )
        db.add(job)

    try:
        db.commit()
        db.refresh(job)
    except IntegrityError:
        # Race condition fallback on PostgreSQL partial unique index uq_automation_jobs_active_hash
        db.rollback()
        race_job, race_doc = _find_duplicate_active_record(
            db,
            job_type=job_type,
            file_sha256=file_sha256,
            exclude_job_id=retry_job.id if retry_job is not None else None,
        )
        if race_job is not None or race_doc is not None:
            reloaded_retry = (
                db.execute(
                    select(AutomationJob).where(AutomationJob.id == retry_job.id)
                ).scalar_one_or_none()
                if retry_job is not None
                else None
            )
            return _record_duplicate_skip(
                db,
                job_type=job_type,
                watched_file_path=str(stored_path),
                file_name=display_name,
                file_sha256=file_sha256,
                existing_job=race_job,
                existing_doc=race_doc,
                retry_job=reloaded_retry,
            )
        raise

    job_id = job.id

    try:
        # 1) OCR / Raw Text Extraction
        ocr_result = extract_text_from_file(
            stored_path,
            mime_type=resolved_mime,
            filename=display_name,
        )

        # 2) Structured LLM Extraction (graceful zero-API-key fallback to OCR-only mode)
        used_llm_extraction = False
        if _has_extraction_capability(extraction_service, settings=cfg):
            assert extraction_service is not None
            try:
                analysis = extraction_service.analyze(
                    document_type=inbox_type,
                    ocr_result=ocr_result,
                    db=db,
                )
                used_llm_extraction = True
            except LlmUnavailableError as exc:
                if exc.code == "LLM_UNAVAILABLE" and not cfg.gemini_api_key.strip():
                    analysis = _build_ocr_only_fallback_analysis(
                        inbox_type=inbox_type,
                        raw_text=ocr_result.raw_text,
                    )
                else:
                    raise
        else:
            analysis = _build_ocr_only_fallback_analysis(
                inbox_type=inbox_type,
                raw_text=ocr_result.raw_text,
            )

        # 3) Persist Document
        doc = Document(
            case_id=linked_case.id if linked_case is not None else None,
            document_type=DocumentType(inbox_type),
            original_filename=display_name,
            storage_path=str(stored_path),
            mime_type=resolved_mime[:100],
            file_size_bytes=len(content),
            file_sha256=file_sha256,
            extraction_method=ocr_result.extraction_method,
            raw_text=ocr_result.raw_text,
            ocr_confidence=ocr_result.ocr_confidence,
            is_uncertain=analysis.is_uncertain,
            extracted_json=dict(analysis.extracted_data),
            uncertain_fields=list(analysis.uncertain_fields),
            missing_fields=list(analysis.missing_fields),
            injection_warning=analysis.injection_warning,
            review_status="PENDING_REVIEW",
            uploaded_by=current_user.id,
        )
        db.add(doc)
        db.flush()

        target_case = linked_case
        supplier_quote_summary: dict[str, Any] | None = None

        # 4) Domain Entity Creation
        if inbox_type == "CUSTOMER_RFQ" and target_case is None:
            target_case = _create_case_from_extracted_rfq(
                db=db,
                document=doc,
                extracted_data=dict(analysis.extracted_data),
                requires_manual_surcharge=analysis.requires_manual_surcharge,
                current_user=current_user,
            )
        elif inbox_type == "SUPPLIER_QUOTE" and target_case is not None and used_llm_extraction:
            supplier_quote_summary = _try_create_supplier_quote_from_extraction(
                db=db,
                linked_case=target_case,
                document=doc,
                extracted_data=dict(analysis.extracted_data),
                erp_client=erp_client,
            )

        summary_payload: dict[str, Any] = {
            "file_name": display_name,
            "inbox_type": inbox_type,
            "extraction_method": ocr_result.extraction_method,
            "ocr_confidence": f"{ocr_result.ocr_confidence:.2f}",
            "used_llm_extraction": used_llm_extraction,
            "document_id": doc.id,
            "case_id": target_case.id if target_case is not None else None,
            "case_no": target_case.case_no if target_case is not None else None,
        }
        if supplier_quote_summary is not None:
            summary_payload["supplier_quote"] = supplier_quote_summary

        # 5) Optional AI Agent Auto-Run (skip risky/low-confidence docs; non-fatal if agent errors)
        should_run_agent = rules.auto_run_agent if auto_run_agent is None else auto_run_agent
        if should_run_agent and (bool(doc.is_uncertain) or bool(doc.injection_warning)):
            should_run_agent = False
            summary_payload["agent_skipped_reason"] = "OCR_UNCERTAIN_OR_INJECTION_WARNING"

        job_row = db.execute(select(AutomationJob).where(AutomationJob.id == job_id)).scalar_one()
        job_row.document_id = doc.id
        job_row.case_id = target_case.id if target_case is not None else None
        job_row.status = "SUCCEEDED"
        job_row.error_message = None
        job_row.finished_at = datetime.now(UTC)
        job_row.result_summary = json.dumps(summary_payload, ensure_ascii=False)
        db.add(job_row)
        db.commit()
        db.refresh(job_row)

        agent_run_id: int | None = None
        if (
            should_run_agent
            and target_case is not None
            and erp_client is not None
            and _has_agent_capability(llm_driver, settings=cfg)
        ):
            try:
                agent_prompt = (
                    f"Automated inbox processing triggered for {inbox_type} "
                    f"document '{display_name}' (document_id={doc.id})."
                )
                agent_run = run_agent(
                    db,
                    case_id=target_case.id,
                    user_prompt=agent_prompt,
                    trigger_source="FOLDER_AUTOMATION",
                    current_user=current_user,
                    erp_client=erp_client,
                    llm_driver=llm_driver,
                    extraction_service=extraction_service,
                    embedding_driver=embedding_driver,
                )
                agent_run_id = agent_run.id
                summary_payload["agent_run_id"] = agent_run_id
                summary_payload["agent_run_status"] = agent_run.run_status
                job_row = db.execute(
                    select(AutomationJob).where(AutomationJob.id == job_id)
                ).scalar_one()
                job_row.result_summary = json.dumps(summary_payload, ensure_ascii=False)
                db.add(job_row)
                db.commit()
            except Exception as agent_exc:
                db.rollback()
                logger.warning(
                    "Non-fatal AI Agent error after automation job %d succeeded: %s",
                    job_id,
                    type(agent_exc).__name__,
                )
                summary_payload["agent_error"] = _sanitize_error_message(agent_exc)
                job_row = db.execute(
                    select(AutomationJob).where(AutomationJob.id == job_id)
                ).scalar_one()
                job_row.result_summary = json.dumps(summary_payload, ensure_ascii=False)
                db.add(job_row)
                db.commit()

        return AutomationDropResponse(
            job_id=job_id,
            job_type=job_type,
            file_name=display_name,
            file_hash_sha256=file_sha256,
            status="SUCCEEDED",
            document_id=doc.id,
            case_id=target_case.id if target_case is not None else None,
            case_no=target_case.case_no if target_case is not None else None,
            existing_document_id=None,
            existing_case_id=None,
            agent_run_id=agent_run_id,
            message=f"문서 '{display_name}' 자동 처리가 완료되었습니다.",
        )

    except IntegrityError:
        # Handle concurrent document/job SHA-256 race gracefully
        db.rollback()
        race_job, race_doc = _find_duplicate_active_record(
            db,
            job_type=job_type,
            file_sha256=file_sha256,
            exclude_job_id=job_id,
        )
        if race_job is not None or race_doc is not None:
            current_job = db.execute(
                select(AutomationJob).where(AutomationJob.id == job_id)
            ).scalar_one_or_none()
            return _record_duplicate_skip(
                db,
                job_type=job_type,
                watched_file_path=str(stored_path),
                file_name=display_name,
                file_sha256=file_sha256,
                existing_job=race_job,
                existing_doc=race_doc,
                retry_job=current_job,
            )
        err_msg = "Database integrity error occurred during automation processing."
        failed_job = db.execute(
            select(AutomationJob).where(AutomationJob.id == job_id)
        ).scalar_one()
        failed_job.status = "FAILED"
        failed_job.error_message = err_msg
        failed_job.finished_at = datetime.now(UTC)
        failed_job.result_summary = json.dumps(
            {"file_name": display_name, "error": err_msg},
            ensure_ascii=False,
        )
        db.add(failed_job)
        db.commit()
        return AutomationDropResponse(
            job_id=job_id,
            job_type=job_type,
            file_name=display_name,
            file_hash_sha256=file_sha256,
            status="FAILED",
            document_id=None,
            case_id=linked_case.id if linked_case is not None else None,
            case_no=linked_case.case_no if linked_case is not None else None,
            existing_document_id=None,
            existing_case_id=None,
            agent_run_id=None,
            message=err_msg,
        )

    except Exception as exc:
        db.rollback()
        err_msg = _sanitize_error_message(exc)
        logger.warning("Automation job %d failed for '%s': %s", job_id, display_name, err_msg)
        failed_job = db.execute(
            select(AutomationJob).where(AutomationJob.id == job_id)
        ).scalar_one()
        failed_job.status = "FAILED"
        failed_job.error_message = err_msg
        failed_job.finished_at = datetime.now(UTC)
        failed_job.result_summary = json.dumps(
            {"file_name": display_name, "error": err_msg},
            ensure_ascii=False,
        )
        db.add(failed_job)
        db.commit()
        return AutomationDropResponse(
            job_id=job_id,
            job_type=job_type,
            file_name=display_name,
            file_hash_sha256=file_sha256,
            status="FAILED",
            document_id=None,
            case_id=linked_case.id if linked_case is not None else None,
            case_no=linked_case.case_no if linked_case is not None else None,
            existing_document_id=None,
            existing_case_id=None,
            agent_run_id=None,
            message=err_msg,
        )


async def drop_inbox_upload(
    db: Session,
    *,
    file: UploadFile,
    inbox_type: InboxType,
    current_user: User,
    case_id: int | None = None,
    auto_run_agent: bool | None = None,
    extraction_service: DocumentExtractionService | None = None,
    erp_client: ErpClient | None = None,
    llm_driver: AgentLlmDriver | None = None,
    embedding_driver: EmbeddingDriver | None = None,
    settings: Settings | None = None,
) -> AutomationDropResponse:
    """Validate, stream-hash, and process an uploaded file dropped into Web Dropzone."""
    cfg = settings or get_settings()

    if inbox_type == "SUPPLIER_QUOTE" and case_id is None:
        raise AppError(
            "case_id is required when inbox_type is SUPPLIER_QUOTE.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"field": "case_id", "inbox_type": inbox_type},
        )

    if case_id is not None:
        linked_case = db.execute(select(RfqCase).where(RfqCase.id == case_id)).scalar_one_or_none()
        if linked_case is None:
            raise NotFoundError(
                f"RFQ case {case_id} was not found.",
                details={"case_id": case_id},
            )
        _assert_case_allows_document_mutation(linked_case, action="AUTOMATION_INBOX_DROP")

    safe_name, _ext, resolved_mime = validate_automation_filename(file.filename, file.content_type)
    content, sha256_hex, _size_bytes = await read_and_hash_upload_file(
        file,
        safe_name=safe_name,
        settings=cfg,
        chunk_size=STREAM_CHUNK_BYTES,
    )

    return process_inbox_file(
        db,
        inbox_type=inbox_type,
        original_filename=file.filename or safe_name,
        content=content,
        file_sha256=sha256_hex,
        mime_type=resolved_mime,
        current_user=current_user,
        case_id=case_id,
        auto_run_agent=auto_run_agent,
        source_path=None,
        retry_job=None,
        extraction_service=extraction_service,
        erp_client=erp_client,
        llm_driver=llm_driver,
        embedding_driver=embedding_driver,
        settings=cfg,
    )


def scan_local_inbox(
    db: Session,
    *,
    current_user: User,
    extraction_service: DocumentExtractionService | None = None,
    erp_client: ErpClient | None = None,
    llm_driver: AgentLlmDriver | None = None,
    embedding_driver: EmbeddingDriver | None = None,
    settings: Settings | None = None,
) -> AutomationScanResponse:
    """Scan local inbox directory (and optional customer_rfq subdir) for supported files."""
    cfg = settings or get_settings()
    rules = get_automation_rules(db)
    inbox_dir = _resolve_inbox_dir(settings=cfg, rules=rules)

    if not rules.enabled or not rules.watch_customer_rfq:
        return AutomationScanResponse(
            scanned_dir=str(inbox_dir),
            scanned_files=0,
            succeeded_count=0,
            skipped_duplicate_count=0,
            failed_count=0,
            jobs=[],
        )

    scan_dirs: list[Path] = [inbox_dir]
    customer_rfq_subdir = (inbox_dir / "customer_rfq").resolve()
    if customer_rfq_subdir.is_dir() and customer_rfq_subdir.is_relative_to(
        cfg.resolved_storage_dir.resolve()
    ):
        scan_dirs.append(customer_rfq_subdir)

    candidate_files: list[Path] = []
    seen_paths: set[Path] = set()
    for directory in scan_dirs:
        for entry in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_file() or entry.name.startswith("."):
                continue
            resolved_entry = entry.resolve()
            if not resolved_entry.is_relative_to(cfg.resolved_storage_dir.resolve()):
                continue
            if resolved_entry not in seen_paths:
                seen_paths.add(resolved_entry)
                candidate_files.append(resolved_entry)

    jobs: list[AutomationDropResponse] = []
    succeeded_count = 0
    skipped_duplicate_count = 0
    failed_count = 0

    processed_dir = (inbox_dir / "processed").resolve()
    failed_dir = (inbox_dir / "failed").resolve()

    for file_path in candidate_files:
        try:
            safe_name, _ext, resolved_mime = validate_automation_filename(file_path.name)
            content, sha256_hex, _size_bytes = _read_and_hash_disk_file(
                file_path,
                safe_name=safe_name,
                settings=cfg,
            )
        except AppError as exc:
            # Record failed job for unsupported/empty/oversized file and move out of inbox/
            now_utc = datetime.now(UTC)
            err_msg = _sanitize_error_message(exc)
            moved_failed_path = _move_scanned_file(file_path, failed_dir, settings=cfg)
            failed_job = AutomationJob(
                job_type="WATCH_CUSTOMER_RFQ",
                watched_file_path=str(moved_failed_path),
                file_sha256=None,
                status="FAILED",
                attempt_count=1,
                error_message=err_msg,
                result_summary=json.dumps(
                    {
                        "file_name": file_path.name,
                        "error_code": exc.code,
                        "error": err_msg,
                    },
                    ensure_ascii=False,
                ),
                started_at=now_utc,
                finished_at=now_utc,
            )
            db.add(failed_job)
            db.commit()
            db.refresh(failed_job)
            jobs.append(
                AutomationDropResponse(
                    job_id=failed_job.id,
                    job_type="WATCH_CUSTOMER_RFQ",
                    file_name=file_path.name,
                    file_hash_sha256="",
                    status="FAILED",
                    message=err_msg,
                )
            )
            failed_count += 1
            continue

        result = process_inbox_file(
            db,
            inbox_type="CUSTOMER_RFQ",
            original_filename=file_path.name,
            content=content,
            file_sha256=sha256_hex,
            mime_type=resolved_mime,
            current_user=current_user,
            case_id=None,
            source_path=file_path,
            retry_job=None,
            extraction_service=extraction_service,
            erp_client=erp_client,
            llm_driver=llm_driver,
            embedding_driver=embedding_driver,
            settings=cfg,
        )

        # Move processed/failed file out of inbox/ so subsequent scans don't re-process it
        if file_path.exists():
            dest_dir = (
                processed_dir
                if result.status in ("SUCCEEDED", "SKIPPED_DUPLICATE")
                else failed_dir
            )
            moved_path = _move_scanned_file(file_path, dest_dir, settings=cfg)
            job_row = db.execute(
                select(AutomationJob).where(AutomationJob.id == result.job_id)
            ).scalar_one_or_none()
            if job_row is not None:
                job_row.watched_file_path = str(moved_path)
                db.add(job_row)
            if result.status == "SUCCEEDED" and result.document_id is not None:
                doc_row = db.execute(
                    select(Document).where(Document.id == result.document_id)
                ).scalar_one_or_none()
                if doc_row is not None:
                    doc_row.storage_path = str(moved_path)
                    db.add(doc_row)
            db.commit()

        jobs.append(result)
        if result.status == "SUCCEEDED":
            succeeded_count += 1
        elif result.status == "SKIPPED_DUPLICATE":
            skipped_duplicate_count += 1
        else:
            failed_count += 1

    return AutomationScanResponse(
        scanned_dir=str(inbox_dir),
        scanned_files=len(jobs),
        succeeded_count=succeeded_count,
        skipped_duplicate_count=skipped_duplicate_count,
        failed_count=failed_count,
        jobs=jobs,
    )


def retry_automation_job(
    db: Session,
    *,
    job_id: int,
    current_user: User,
    extraction_service: DocumentExtractionService | None = None,
    erp_client: ErpClient | None = None,
    llm_driver: AgentLlmDriver | None = None,
    embedding_driver: EmbeddingDriver | None = None,
    settings: Settings | None = None,
) -> AutomationDropResponse:
    """Retry a FAILED automation job by safely re-reading its watched_file_path."""
    cfg = settings or get_settings()
    job = db.execute(select(AutomationJob).where(AutomationJob.id == job_id)).scalar_one_or_none()
    if job is None:
        raise NotFoundError(
            f"Automation job {job_id} was not found.",
            details={"job_id": job_id},
        )

    if job.status != "FAILED":
        raise ConflictError(
            f"Automation job {job_id} is in '{job.status}' status; "
            "only FAILED jobs can be retried.",
            code="INVALID_JOB_STATE",
            details={"job_id": job_id, "current_status": job.status},
        )

    inbox_type = JOB_TYPE_TO_INBOX_TYPE.get(job.job_type)
    if inbox_type is None:
        raise AppError(
            f"Automation job type '{job.job_type}' does not support inbox file retry.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"job_id": job_id, "job_type": job.job_type},
        )

    if not job.watched_file_path:
        raise NotFoundError(
            f"Automation job {job_id} has no stored file path to retry.",
            details={"job_id": job_id},
        )

    resolved_path = _ensure_inside_storage_root(Path(job.watched_file_path), settings=cfg)
    if not resolved_path.is_file():
        raise NotFoundError(
            f"Stored file for automation job {job_id} was not found on disk.",
            details={"job_id": job_id},
        )

    summary_dict = _parse_result_summary(job.result_summary)
    original_name = _extract_job_file_name(job, summary_dict) or resolved_path.name
    safe_name, _ext, resolved_mime = validate_automation_filename(original_name)
    content, sha256_hex, _size_bytes = _read_and_hash_disk_file(
        resolved_path,
        safe_name=safe_name,
        settings=cfg,
    )

    return process_inbox_file(
        db,
        inbox_type=inbox_type,
        original_filename=original_name,
        content=content,
        file_sha256=sha256_hex,
        mime_type=resolved_mime,
        current_user=current_user,
        case_id=job.case_id,
        source_path=resolved_path,
        retry_job=job,
        extraction_service=extraction_service,
        erp_client=erp_client,
        llm_driver=llm_driver,
        embedding_driver=embedding_driver,
        settings=cfg,
    )


def list_automation_jobs(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    status_filter: str | None = None,
    job_type_filter: str | None = None,
) -> AutomationJobListResponse:
    """List paginated automation jobs ordered newest-first with optional filters."""
    stmt = select(AutomationJob)
    if status_filter is not None:
        stmt = stmt.where(AutomationJob.status == status_filter)
    if job_type_filter is not None:
        stmt = stmt.where(AutomationJob.job_type == job_type_filter)

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    jobs = list(
        db.execute(
            stmt.order_by(AutomationJob.created_at.desc(), AutomationJob.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    case_ids = {job.case_id for job in jobs if job.case_id is not None}
    case_no_map = _resolve_case_no_map(db, case_ids)

    return AutomationJobListResponse(
        items=[
            serialize_automation_job(job, case_no=case_no_map.get(job.case_id or -1))
            for job in jobs
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_automation_job_detail(db: Session, *, job_id: int) -> AutomationJobItem:
    """Fetch a single automation job record with parsed summary details."""
    job = db.execute(select(AutomationJob).where(AutomationJob.id == job_id)).scalar_one_or_none()
    if job is None:
        raise NotFoundError(
            f"Automation job {job_id} was not found.",
            details={"job_id": job_id},
        )
    case_no = (
        _resolve_case_no_map(db, {job.case_id}).get(job.case_id)
        if job.case_id is not None
        else None
    )
    return serialize_automation_job(job, case_no=case_no)
