"""Document upload, OCR/AI structured analysis, human review, and download router."""

from __future__ import annotations

import gc
import logging
import math
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import (
    AppError,
    ConflictError,
    ForbiddenError,
    InvalidStateTransitionError,
    NotFoundError,
    ValidationError,
)
from app.core.security import get_current_user
from app.db import get_db
from app.models.cases import Document, RfqCase, RfqCaseItem
from app.models.enums import CaseStatus, DocumentType
from app.models.master import Customer, ProductCache, ProductTradeMeta, User
from app.models.procurement import SupplierQuote, SupplierQuoteItem
from app.schemas.documents import (
    CustomerRfqConfirmedData,
    DocumentDetailResponse,
    DocumentListItem,
    DocumentListResponse,
    DocumentReviewRequest,
    DocumentReviewResponse,
    DocumentUploadResponse,
    ReviewStatus,
    SupplierQuoteConfirmedData,
    UploadDocumentType,
    format_decimal_2_optional,
)
from app.services.erp_client import ErpClient, get_erp_client
from app.services.extraction_service import (
    DocumentExtractionService,
    get_extraction_service,
    is_non_fob_incoterms,
    normalize_country,
)
from app.services.ocr_service import (
    extract_text_from_file,
    read_and_hash_upload_file,
    sanitize_filename,
    save_validated_upload,
    validate_upload_filename,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])

DECIMAL_2 = Decimal("0.01")
_BLOCKED_REVIEW_CASE_STATUSES: frozenset[CaseStatus] = frozenset(
    {
        CaseStatus.APPROVED,
        CaseStatus.ORDERED,
        CaseStatus.INVOICED,
        CaseStatus.CANCELLED,
    }
)


def _is_postgresql(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _safe_unlink(path: Path) -> None:
    """Best-effort temp file cleanup that never masks the primary HTTP error (WinError 32)."""
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        gc.collect()
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning(
                "Could not remove temporary upload file '%s' (%s); preserving primary error.",
                path.name,
                exc,
            )
    except OSError as exc:
        logger.warning(
            "Could not remove temporary upload file '%s' (%s); preserving primary error.",
            path.name,
            exc,
        )


def _assert_case_allows_document_mutation(
    linked_case: RfqCase | None,
    *,
    action: str,
    document_id: int | None = None,
) -> None:
    """Block upload/re-analysis/review mutations when linked case is approved or terminal."""
    if linked_case is not None and linked_case.status in _BLOCKED_REVIEW_CASE_STATUSES:
        details: dict[str, Any] = {
            "case_id": linked_case.id,
            "case_no": linked_case.case_no,
            "current_status": linked_case.status.value,
            "requested_action": action,
            "blocked_statuses": sorted(s.value for s in _BLOCKED_REVIEW_CASE_STATUSES),
        }
        if document_id is not None:
            details["document_id"] = document_id
        raise InvalidStateTransitionError(
            f"Cannot perform '{action}' while linked case {linked_case.case_no} "
            f"is in '{linked_case.status.value}' status.",
            details=details,
        )


def _resolve_stored_file(storage_path: str, *, document_id: int) -> Path:
    """Verify stored file resides inside the configured storage root and exists on disk."""
    storage_root = get_settings().resolved_storage_dir.resolve()
    resolved = Path(storage_path).resolve()
    if not resolved.is_relative_to(storage_root):
        raise ForbiddenError(
            f"Stored file path for document {document_id} is outside the allowed storage root.",
            code="FORBIDDEN",
            details={"document_id": document_id},
        )
    if not resolved.is_file():
        raise NotFoundError(
            f"Stored file for document {document_id} was not found on disk.",
            details={"document_id": document_id},
        )
    return resolved


def _generate_case_no(db: Session) -> str:
    """Generate concurrency-safe CASE-YYYY-NNN via PostgreSQL seq_case_no (SQLite fallback)."""
    year = datetime.now(UTC).year
    if _is_postgresql(db):
        seq_val = int(db.execute(text("SELECT nextval('seq_case_no')")).scalar_one())
        return f"CASE-{year}-{seq_val:03d}"

    # SQLite fallback for unit tests
    max_id = int(db.execute(select(func.coalesce(func.max(RfqCase.id), 0))).scalar_one())
    candidate_num = max_id + 1
    while True:
        candidate = f"CASE-{year}-{candidate_num:03d}"
        exists = db.execute(
            select(RfqCase.id).where(RfqCase.case_no == candidate)
        ).scalar_one_or_none()
        if exists is None:
            return candidate
        candidate_num += 1


def _match_active_customer(db: Session, customer_name: str | None) -> Customer | None:
    if not customer_name or not customer_name.strip():
        return None
    normalized = customer_name.strip().lower()
    return db.execute(
        select(Customer).where(
            func.lower(Customer.company_name) == normalized,
            Customer.status == "ACTIVE",
        )
    ).scalar_one_or_none()


def _match_product_by_part_number(db: Session, part_number: str | None) -> ProductCache | None:
    if not part_number or not part_number.strip():
        return None
    normalized = part_number.strip().upper()
    return db.execute(
        select(ProductCache).where(func.upper(func.trim(ProductCache.part_number)) == normalized)
    ).scalar_one_or_none()


def _resolve_case_no_map(db: Session, case_ids: set[int]) -> dict[int, str]:
    if not case_ids:
        return {}
    rows = db.execute(select(RfqCase.id, RfqCase.case_no).where(RfqCase.id.in_(case_ids))).all()
    return {int(row[0]): str(row[1]) for row in rows}


def _extract_rfq_candidate_part_numbers(doc: Document) -> list[tuple[str, str]]:
    """Return deduplicated (display, normalized_upper) part numbers from CUSTOMER_RFQ JSON."""
    if doc.document_type != DocumentType.CUSTOMER_RFQ or not isinstance(doc.extracted_json, dict):
        return []
    raw_items = doc.extracted_json.get("items")
    if not isinstance(raw_items, list):
        return []
    seen_norm: set[str] = set()
    candidates: list[tuple[str, str]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_part = item.get("extracted_part_number")
        if not isinstance(raw_part, str):
            continue
        cleaned = raw_part.strip()
        if not cleaned:
            continue
        norm = cleaned.upper()
        if norm not in seen_norm:
            seen_norm.add(norm)
            candidates.append((cleaned, norm))
    return candidates


def _lookup_known_part_numbers(db: Session, normalized_parts: set[str]) -> set[str]:
    """Batch-check which normalized part numbers exist in products_cache."""
    if not normalized_parts:
        return set()
    rows = db.execute(
        select(func.upper(func.trim(ProductCache.part_number))).where(
            func.upper(func.trim(ProductCache.part_number)).in_(normalized_parts)
        )
    ).scalars()
    return {str(part) for part in rows if part}


def _compute_unmatched_part_numbers(
    db: Session,
    doc: Document,
    *,
    known_part_numbers: set[str] | None = None,
) -> list[str]:
    """Return CUSTOMER_RFQ extracted part numbers that do not exactly match products_cache."""
    candidates = _extract_rfq_candidate_part_numbers(doc)
    if not candidates:
        return []
    known = (
        known_part_numbers
        if known_part_numbers is not None
        else _lookup_known_part_numbers(db, {norm for _, norm in candidates})
    )
    return [display for display, norm in candidates if norm not in known]


def _to_upload_response(
    doc: Document,
    case_no: str | None,
    *,
    unmatched_part_numbers: list[str] | None = None,
) -> DocumentUploadResponse:
    return DocumentUploadResponse(
        document_id=doc.id,
        file_name=doc.original_filename,
        file_hash_sha256=doc.file_sha256,
        document_type=doc.document_type.value,
        extraction_method=doc.extraction_method,
        ocr_confidence=format_decimal_2_optional(doc.ocr_confidence),
        is_uncertain=doc.is_uncertain,
        review_status=doc.review_status,
        case_id=doc.case_id,
        case_no=case_no,
        extracted_data=doc.extracted_json,
        uncertain_fields=list(doc.uncertain_fields or []),
        missing_fields=list(doc.missing_fields or []),
        unmatched_part_numbers=list(unmatched_part_numbers or []),
        injection_warning=doc.injection_warning,
        created_at=doc.created_at,
    )


def _to_list_item(
    doc: Document,
    case_no: str | None,
    *,
    unmatched_part_numbers: list[str] | None = None,
) -> DocumentListItem:
    return DocumentListItem(
        document_id=doc.id,
        file_name=doc.original_filename,
        file_hash_sha256=doc.file_sha256,
        document_type=doc.document_type.value,
        extraction_method=doc.extraction_method,
        ocr_confidence=format_decimal_2_optional(doc.ocr_confidence),
        is_uncertain=doc.is_uncertain,
        review_status=doc.review_status,
        case_id=doc.case_id,
        case_no=case_no,
        extracted_data=doc.extracted_json,
        uncertain_fields=list(doc.uncertain_fields or []),
        missing_fields=list(doc.missing_fields or []),
        unmatched_part_numbers=list(unmatched_part_numbers or []),
        injection_warning=doc.injection_warning,
        created_at=doc.created_at,
        mime_type=doc.mime_type,
        file_size_bytes=doc.file_size_bytes,
        reviewed_by=doc.reviewed_by,
        reviewed_at=doc.reviewed_at,
        uploaded_by=doc.uploaded_by,
    )


def _to_detail_response(
    doc: Document,
    case_no: str | None,
    *,
    unmatched_part_numbers: list[str] | None = None,
) -> DocumentDetailResponse:
    return DocumentDetailResponse(
        document_id=doc.id,
        file_name=doc.original_filename,
        file_hash_sha256=doc.file_sha256,
        document_type=doc.document_type.value,
        extraction_method=doc.extraction_method,
        ocr_confidence=format_decimal_2_optional(doc.ocr_confidence),
        is_uncertain=doc.is_uncertain,
        review_status=doc.review_status,
        case_id=doc.case_id,
        case_no=case_no,
        extracted_data=doc.extracted_json,
        uncertain_fields=list(doc.uncertain_fields or []),
        missing_fields=list(doc.missing_fields or []),
        unmatched_part_numbers=list(unmatched_part_numbers or []),
        injection_warning=doc.injection_warning,
        created_at=doc.created_at,
        mime_type=doc.mime_type,
        file_size_bytes=doc.file_size_bytes,
        reviewed_by=doc.reviewed_by,
        reviewed_at=doc.reviewed_at,
        uploaded_by=doc.uploaded_by,
        raw_text=doc.raw_text,
        updated_at=doc.updated_at,
    )


def _register_supplier_entry(
    entry: Any,
    by_id: dict[int, tuple[int, str | None, str]],
    by_code: dict[str, tuple[int, str | None, str]],
    by_name: dict[str, tuple[int, str | None, str]],
) -> None:
    """Index a verified ERP/cache supplier dictionary by ID, code, and name."""
    if not isinstance(entry, dict) or entry.get("is_active", True) is False:
        return

    raw_id = entry.get("erp_supplier_id")
    if raw_id is None:
        raw_id = entry.get("id")
    if not isinstance(raw_id, int) or isinstance(raw_id, bool) or raw_id <= 0:
        return

    raw_code = entry.get("erp_supplier_code") or entry.get("supplier_code")
    code = str(raw_code).strip() if raw_code else None
    raw_name = entry.get("supplier_name")
    name = str(raw_name).strip() if raw_name else ""

    record = (raw_id, code, name)
    by_id.setdefault(raw_id, record)
    if code:
        by_code.setdefault(code.upper(), record)
    if name:
        by_name.setdefault(name.lower(), record)


def _resolve_supplier_identity(
    db: Session,
    *,
    requested_code: str | None,
    confirmed: SupplierQuoteConfirmedData,
    erp_client: ErpClient | None = None,
) -> tuple[int, str | None, str]:
    """Strictly resolve and verify supplier against products_cache.suppliers_json and Mock ERP."""
    req_code = (requested_code or "").strip() or None
    conf_code = (confirmed.erp_supplier_code or "").strip() or None
    if req_code is not None and conf_code is not None and req_code.upper() != conf_code.upper():
        raise ValidationError(
            f"Conflicting supplier codes provided ('{req_code}' vs '{conf_code}').",
            code="SUPPLIER_NOT_FOUND",
            status_code=422,
            details={
                "requested_code": req_code,
                "confirmed_code": conf_code,
            },
        )

    effective_code = req_code or conf_code
    effective_name = confirmed.supplier_name.strip()
    effective_id = confirmed.erp_supplier_id

    by_id: dict[int, tuple[int, str | None, str]] = {}
    by_code: dict[str, tuple[int, str | None, str]] = {}
    by_name: dict[str, tuple[int, str | None, str]] = {}

    for product in db.execute(select(ProductCache)).scalars():
        entries = product.suppliers_json or []
        if not isinstance(entries, list):
            continue
        for entry in entries:
            _register_supplier_entry(entry, by_id, by_code, by_name)

    def _match_registry() -> tuple[int, str | None, str] | None:
        if effective_id is not None and effective_code is not None:
            id_hit = by_id.get(effective_id)
            code_hit = by_code.get(effective_code.upper())
            if id_hit is not None and code_hit is not None and id_hit[0] == code_hit[0]:
                return id_hit
            return None
        if effective_id is not None:
            return by_id.get(effective_id)
        if effective_code is not None:
            return by_code.get(effective_code.upper())
        return by_name.get(effective_name.lower())

    matched = _match_registry()

    if matched is None and erp_client is not None:
        try:
            erp_payload = erp_client.get_suppliers()
        except AppError as exc:
            logger.warning(
                "Mock ERP supplier lookup unavailable (%s); relying on cached suppliers.",
                exc.code,
            )
            erp_payload = None
        if isinstance(erp_payload, dict):
            raw_items = erp_payload.get("items")
            if isinstance(raw_items, list):
                for entry in raw_items:
                    _register_supplier_entry(entry, by_id, by_code, by_name)
            matched = _match_registry()

    if matched is None:
        raise ValidationError(
            "Supplier could not be verified against registered ERP suppliers.",
            code="SUPPLIER_NOT_FOUND",
            status_code=422,
            details={
                "erp_supplier_id": effective_id,
                "erp_supplier_code": effective_code,
                "supplier_name": effective_name,
            },
        )

    resolved_id, resolved_code, resolved_name = matched
    return resolved_id, resolved_code or effective_code, resolved_name or effective_name


def _create_case_from_extracted_rfq(
    *,
    db: Session,
    document: Document,
    extracted_data: dict[str, Any],
    requires_manual_surcharge: bool,
    current_user: User,
) -> RfqCase:
    customer_name = extracted_data.get("customer_name")
    customer_name_str = str(customer_name).strip() if customer_name else None
    matched_customer = _match_active_customer(db, customer_name_str)

    incoterms_raw = extracted_data.get("incoterms")
    incoterms = str(incoterms_raw).strip()[:50] if incoterms_raw else "FOB Busan"
    port_discharge = extracted_data.get("port_of_discharge")
    delivery_text = extracted_data.get("requested_delivery_text")
    delivery_days = extracted_data.get("requested_delivery_days")

    case = RfqCase(
        case_no=_generate_case_no(db),
        customer_id=matched_customer.id if matched_customer else None,
        raw_customer_name=customer_name_str[:200] if customer_name_str else None,
        source_document_id=document.id,
        status=CaseStatus.RECEIVED,
        incoterms=incoterms,
        port_of_discharge=str(port_discharge).strip()[:100] if port_discharge else None,
        requested_delivery_text=str(delivery_text).strip()[:200] if delivery_text else None,
        requested_delivery_days=(
            int(delivery_days)
            if isinstance(delivery_days, int) and delivery_days > 0
            else None
        ),
        requires_manual_surcharge=requires_manual_surcharge,
        assigned_to=current_user.id,
    )
    db.add(case)
    db.flush()

    document.case_id = case.id
    db.add(document)

    raw_items = extracted_data.get("items") or []
    seen_lines: set[int] = set()
    next_line = 1
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            continue
        qty = raw_item.get("quantity")
        if not isinstance(qty, int) or qty <= 0:
            # Skip items missing a valid positive quantity until human review confirms them
            continue
        line_no = raw_item.get("line_no")
        if not isinstance(line_no, int) or line_no < 1 or line_no in seen_lines:
            while next_line in seen_lines:
                next_line += 1
            line_no = next_line
        seen_lines.add(line_no)

        part_no = raw_item.get("extracted_part_number")
        part_no_str = str(part_no).strip()[:100] if part_no else None
        matched_prod = _match_product_by_part_number(db, part_no_str)

        desc_raw = raw_item.get("raw_description") or part_no_str or f"Item {line_no}"
        unit_raw = raw_item.get("unit") or "EA"

        db.add(
            RfqCaseItem(
                case_id=case.id,
                line_no=line_no,
                raw_product_name=str(desc_raw).strip()[:255],
                raw_part_number=part_no_str,
                product_cache_id=matched_prod.id if matched_prod else None,
                quantity=qty,
                unit=str(unit_raw).strip()[:20] or "EA",
                fulfillment_source="PENDING",
                match_confidence=Decimal("100.00") if matched_prod else None,
                is_uncertain=document.is_uncertain,
            )
        )

    return case


@router.post(
    "/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    file: UploadFile = File(...),
    document_type: UploadDocumentType = Form(...),
    case_id: int | None = Form(default=None),
    erp_supplier_code: str | None = Form(default=None),
    auto_create_case: bool = Form(default=True),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    extraction_service: DocumentExtractionService = Depends(get_extraction_service),
) -> DocumentUploadResponse:
    """Upload PDF/Image/XLSX/TXT document, run OCR + tool-disabled LLM extraction, and persist."""
    if document_type == "SUPPLIER_QUOTE" and case_id is None:
        raise AppError(
            "case_id is required when uploading a SUPPLIER_QUOTE document.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"field": "case_id", "document_type": document_type},
        )

    linked_case: RfqCase | None = None
    if case_id is not None:
        linked_case = db.execute(select(RfqCase).where(RfqCase.id == case_id)).scalar_one_or_none()
        if linked_case is None:
            raise NotFoundError(
                f"RFQ case {case_id} was not found.",
                details={"case_id": case_id},
            )
        _assert_case_allows_document_mutation(linked_case, action="UPLOAD_DOCUMENT")

    # Validate extension BEFORE reading any bytes; stream-read & hash in bounded chunks (1 pass)
    safe_name, _ext, resolved_mime = validate_upload_filename(file.filename, file.content_type)
    content, sha256_hex, _size_bytes = await read_and_hash_upload_file(file, safe_name=safe_name)

    existing_doc = db.execute(
        select(Document).where(Document.file_sha256 == sha256_hex)
    ).scalar_one_or_none()
    if existing_doc is not None:
        raise ConflictError(
            "An identical document (matching SHA-256 hash) has already been uploaded.",
            code="DUPLICATE_DOCUMENT",
            details={
                "existing_document_id": existing_doc.id,
                "existing_case_id": existing_doc.case_id,
                "file_hash_sha256": sha256_hex,
            },
        )

    saved = save_validated_upload(
        original_filename=file.filename,
        content=content,
        mime_type=file.content_type,
        precomputed_sha256=sha256_hex,
        sanitized_filename=safe_name,
        resolved_mime_type=resolved_mime,
    )

    try:
        ocr_result = extract_text_from_file(
            saved.storage_path,
            mime_type=saved.mime_type,
            filename=saved.original_filename,
        )
        analysis = extraction_service.analyze(
            document_type=document_type,
            ocr_result=ocr_result,
            db=db,
        )

        extracted_payload = dict(analysis.extracted_data)
        if (
            document_type == "SUPPLIER_QUOTE"
            and erp_supplier_code
            and erp_supplier_code.strip()
            and not extracted_payload.get("erp_supplier_code")
        ):
            extracted_payload["erp_supplier_code"] = erp_supplier_code.strip()[:50]

        doc = Document(
            case_id=linked_case.id if linked_case is not None else None,
            document_type=DocumentType(document_type),
            original_filename=saved.original_filename,
            storage_path=str(saved.storage_path),
            mime_type=saved.mime_type,
            file_size_bytes=saved.file_size_bytes,
            file_sha256=saved.file_sha256,
            extraction_method=ocr_result.extraction_method,
            raw_text=ocr_result.raw_text,
            ocr_confidence=ocr_result.ocr_confidence,
            is_uncertain=analysis.is_uncertain,
            extracted_json=extracted_payload,
            uncertain_fields=analysis.uncertain_fields,
            missing_fields=analysis.missing_fields,
            injection_warning=analysis.injection_warning,
            review_status="PENDING_REVIEW",
            uploaded_by=current_user.id,
        )
        db.add(doc)
        db.flush()

        case_no: str | None = linked_case.case_no if linked_case is not None else None
        if document_type == "CUSTOMER_RFQ" and linked_case is None and auto_create_case:
            created_case = _create_case_from_extracted_rfq(
                db=db,
                document=doc,
                extracted_data=extracted_payload,
                requires_manual_surcharge=analysis.requires_manual_surcharge,
                current_user=current_user,
            )
            case_no = created_case.case_no

        db.commit()
        db.refresh(doc)
        unmatched = _compute_unmatched_part_numbers(db, doc)
        return _to_upload_response(doc, case_no, unmatched_part_numbers=unmatched)
    except IntegrityError as exc:
        db.rollback()
        _safe_unlink(saved.storage_path)
        existing_after_race = db.execute(
            select(Document).where(Document.file_sha256 == sha256_hex)
        ).scalar_one_or_none()
        if existing_after_race is not None:
            raise ConflictError(
                "An identical document (matching SHA-256 hash) has already been uploaded.",
                code="DUPLICATE_DOCUMENT",
                details={
                    "existing_document_id": existing_after_race.id,
                    "existing_case_id": existing_after_race.case_id,
                    "file_hash_sha256": sha256_hex,
                },
            ) from exc
        raise
    except Exception:
        db.rollback()
        _safe_unlink(saved.storage_path)
        raise


@router.get("", response_model=DocumentListResponse)
def list_documents(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    document_type: DocumentType | None = Query(default=None),
    case_id: int | None = Query(default=None),
    review_status: ReviewStatus | None = Query(default=None),
    is_uncertain: bool | None = Query(default=None),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentListResponse:
    """List uploaded documents with pagination and filters ordered by newest first."""
    stmt = select(Document)
    if document_type is not None:
        stmt = stmt.where(Document.document_type == document_type)
    if case_id is not None:
        stmt = stmt.where(Document.case_id == case_id)
    if review_status is not None:
        stmt = stmt.where(Document.review_status == review_status)
    if is_uncertain is not None:
        stmt = stmt.where(Document.is_uncertain == is_uncertain)

    total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    offset = (page - 1) * page_size
    docs = list(
        db.execute(
            stmt.order_by(Document.created_at.desc(), Document.id.desc())
            .offset(offset)
            .limit(page_size)
        ).scalars()
    )
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    case_ids = {doc.case_id for doc in docs if doc.case_id is not None}
    case_no_map = _resolve_case_no_map(db, case_ids)
    all_candidate_parts = {
        norm for doc in docs for _, norm in _extract_rfq_candidate_part_numbers(doc)
    }
    known_parts = _lookup_known_part_numbers(db, all_candidate_parts)

    return DocumentListResponse(
        items=[
            _to_list_item(
                doc,
                case_no_map.get(doc.case_id or -1),
                unmatched_part_numbers=_compute_unmatched_part_numbers(
                    db, doc, known_part_numbers=known_parts
                ),
            )
            for doc in docs
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{document_id}", response_model=DocumentDetailResponse)
def get_document(
    document_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentDetailResponse:
    """Fetch full metadata, raw text, OCR confidence, and structured extraction for a document."""
    doc = db.execute(select(Document).where(Document.id == document_id)).scalar_one_or_none()
    if doc is None:
        raise NotFoundError(
            f"Document {document_id} was not found.",
            details={"document_id": document_id},
        )
    case_no = (
        _resolve_case_no_map(db, {doc.case_id}).get(doc.case_id)
        if doc.case_id is not None
        else None
    )
    unmatched = _compute_unmatched_part_numbers(db, doc)
    return _to_detail_response(doc, case_no, unmatched_part_numbers=unmatched)


@router.post("/{document_id}/analyze", response_model=DocumentDetailResponse)
def reanalyze_document(
    document_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    extraction_service: DocumentExtractionService = Depends(get_extraction_service),
) -> DocumentDetailResponse:
    """Re-run OCR and tool-disabled LLM structured extraction on an uploaded file."""
    doc = db.execute(select(Document).where(Document.id == document_id)).scalar_one_or_none()
    if doc is None:
        raise NotFoundError(
            f"Document {document_id} was not found.",
            details={"document_id": document_id},
        )
    if doc.document_type not in (DocumentType.CUSTOMER_RFQ, DocumentType.SUPPLIER_QUOTE):
        raise AppError(
            f"Document type '{doc.document_type.value}' does not support RFQ/Quote analysis.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"document_id": document_id, "document_type": doc.document_type.value},
        )

    if doc.case_id is not None:
        linked_case = db.execute(
            select(RfqCase).where(RfqCase.id == doc.case_id)
        ).scalar_one_or_none()
        _assert_case_allows_document_mutation(
            linked_case,
            action="REANALYZE_DOCUMENT",
            document_id=doc.id,
        )

    file_path = _resolve_stored_file(doc.storage_path, document_id=doc.id)

    ocr_result = extract_text_from_file(
        file_path,
        mime_type=doc.mime_type,
        filename=doc.original_filename,
    )
    doc_type_literal: UploadDocumentType = (
        "CUSTOMER_RFQ" if doc.document_type == DocumentType.CUSTOMER_RFQ else "SUPPLIER_QUOTE"
    )
    analysis = extraction_service.analyze(
        document_type=doc_type_literal,
        ocr_result=ocr_result,
        db=db,
    )

    doc.extraction_method = ocr_result.extraction_method
    doc.raw_text = ocr_result.raw_text
    doc.ocr_confidence = ocr_result.ocr_confidence
    doc.is_uncertain = analysis.is_uncertain
    doc.extracted_json = analysis.extracted_data
    doc.uncertain_fields = analysis.uncertain_fields
    doc.missing_fields = analysis.missing_fields
    doc.injection_warning = analysis.injection_warning
    doc.review_status = "PENDING_REVIEW"
    doc.reviewed_by = None
    doc.reviewed_at = None

    db.add(doc)
    db.commit()
    db.refresh(doc)

    case_no = (
        _resolve_case_no_map(db, {doc.case_id}).get(doc.case_id)
        if doc.case_id is not None
        else None
    )
    unmatched = _compute_unmatched_part_numbers(db, doc)
    return _to_detail_response(doc, case_no, unmatched_part_numbers=unmatched)


def _format_pydantic_errors(exc: PydanticValidationError) -> list[dict[str, Any]]:
    return [
        {
            "loc": list(err.get("loc", ())),
            "msg": str(err.get("msg", "")),
            "type": str(err.get("type", "")),
        }
        for err in exc.errors()
    ]


@router.patch("/{document_id}/review", response_model=DocumentReviewResponse)
def review_document(
    document_id: int,
    payload: DocumentReviewRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> DocumentReviewResponse:
    """Human review confirmation updating extracted_json and syncing RFQ case or supplier quote."""
    doc = db.execute(select(Document).where(Document.id == document_id)).scalar_one_or_none()
    if doc is None:
        raise NotFoundError(
            f"Document {document_id} was not found.",
            details={"document_id": document_id},
        )
    if doc.document_type not in (DocumentType.CUSTOMER_RFQ, DocumentType.SUPPLIER_QUOTE):
        raise AppError(
            f"Document type '{doc.document_type.value}' cannot be reviewed via this endpoint.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"document_id": document_id, "document_type": doc.document_type.value},
        )

    linked_case: RfqCase | None = None
    if doc.case_id is not None:
        linked_case = db.execute(
            select(RfqCase).where(RfqCase.id == doc.case_id)
        ).scalar_one_or_none()
        _assert_case_allows_document_mutation(
            linked_case,
            action="REVIEW_DOCUMENT",
            document_id=doc.id,
        )

    now_utc = datetime.now(UTC)

    if doc.document_type == DocumentType.CUSTOMER_RFQ:
        try:
            confirmed_rfq = CustomerRfqConfirmedData.model_validate(payload.confirmed_data)
        except PydanticValidationError as exc:
            raise AppError(
                "Invalid confirmed_data for CUSTOMER_RFQ.",
                code="REQUEST_SCHEMA_ERROR",
                status_code=422,
                details={"errors": _format_pydantic_errors(exc)},
            ) from exc

        confirmed_dict = confirmed_rfq.to_storage_dict()
        effective_incoterms = (
            confirmed_rfq.incoterms
            or (linked_case.incoterms if linked_case is not None else None)
            or "FOB Busan"
        )
        requires_surcharge = is_non_fob_incoterms(effective_incoterms)
        confirmed_dict["incoterms"] = effective_incoterms
        confirmed_dict["requires_manual_surcharge"] = requires_surcharge
        matched_customer = _match_active_customer(db, confirmed_rfq.customer_name)

        if linked_case is None:
            linked_case = RfqCase(
                case_no=_generate_case_no(db),
                customer_id=matched_customer.id if matched_customer else None,
                raw_customer_name=confirmed_rfq.customer_name,
                source_document_id=doc.id,
                status=CaseStatus.RECEIVED,
                incoterms=effective_incoterms,
                port_of_discharge=confirmed_rfq.port_of_discharge,
                requested_delivery_text=confirmed_rfq.requested_delivery_text,
                requested_delivery_days=confirmed_rfq.requested_delivery_days,
                requires_manual_surcharge=requires_surcharge,
                assigned_to=current_user.id,
            )
            db.add(linked_case)
            db.flush()
            doc.case_id = linked_case.id
        else:
            linked_case.raw_customer_name = confirmed_rfq.customer_name
            linked_case.customer_id = matched_customer.id if matched_customer else None
            linked_case.incoterms = effective_incoterms
            linked_case.port_of_discharge = confirmed_rfq.port_of_discharge
            linked_case.requested_delivery_text = confirmed_rfq.requested_delivery_text
            linked_case.requested_delivery_days = confirmed_rfq.requested_delivery_days
            linked_case.requires_manual_surcharge = requires_surcharge
            db.add(linked_case)

        existing_items = list(
            db.execute(
                select(RfqCaseItem).where(RfqCaseItem.case_id == linked_case.id)
            ).scalars()
        )
        existing_by_line = {item.line_no: item for item in existing_items}
        confirmed_lines: set[int] = set()

        for confirmed_item in confirmed_rfq.items:
            confirmed_lines.add(confirmed_item.line_no)
            matched_prod = _match_product_by_part_number(db, confirmed_item.extracted_part_number)
            existing_row = existing_by_line.get(confirmed_item.line_no)
            if existing_row is not None:
                existing_row.raw_product_name = confirmed_item.raw_description
                existing_row.raw_part_number = confirmed_item.extracted_part_number
                existing_row.product_cache_id = matched_prod.id if matched_prod else None
                existing_row.quantity = confirmed_item.quantity
                existing_row.unit = confirmed_item.unit
                existing_row.match_confidence = Decimal("100.00") if matched_prod else None
                existing_row.is_uncertain = False
                db.add(existing_row)
            else:
                db.add(
                    RfqCaseItem(
                        case_id=linked_case.id,
                        line_no=confirmed_item.line_no,
                        raw_product_name=confirmed_item.raw_description,
                        raw_part_number=confirmed_item.extracted_part_number,
                        product_cache_id=matched_prod.id if matched_prod else None,
                        quantity=confirmed_item.quantity,
                        unit=confirmed_item.unit,
                        fulfillment_source="PENDING",
                        match_confidence=Decimal("100.00") if matched_prod else None,
                        is_uncertain=False,
                    )
                )

        for old_line_no, old_item in existing_by_line.items():
            if old_line_no not in confirmed_lines:
                db.delete(old_item)

        doc.extracted_json = confirmed_dict
        doc.review_status = "CONFIRMED"
        doc.is_uncertain = False
        doc.uncertain_fields = []
        doc.missing_fields = []
        doc.reviewed_by = current_user.id
        doc.reviewed_at = now_utc
        db.add(doc)
        db.commit()
        db.refresh(doc)
        db.refresh(linked_case)

        return DocumentReviewResponse(
            document_id=doc.id,
            review_status=doc.review_status,
            case_id=linked_case.id,
            case_no=linked_case.case_no,
            case_status=linked_case.status.value,
            reviewed_by=current_user.id,
            reviewed_at=doc.reviewed_at or now_utc,
        )

    # ------------------------------------------------------------------
    # SUPPLIER_QUOTE review -> upsert SupplierQuote & SupplierQuoteItem
    # ------------------------------------------------------------------
    if linked_case is None:
        raise AppError(
            "SUPPLIER_QUOTE document must be linked to an existing RFQ case before review.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"document_id": doc.id},
        )

    try:
        confirmed_sq = SupplierQuoteConfirmedData.model_validate(payload.confirmed_data)
    except PydanticValidationError as exc:
        raise AppError(
            "Invalid confirmed_data for SUPPLIER_QUOTE.",
            code="REQUEST_SCHEMA_ERROR",
            status_code=422,
            details={"errors": _format_pydantic_errors(exc)},
        ) from exc

    case_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == linked_case.id)
            .order_by(RfqCaseItem.line_no.asc())
        ).scalars()
    )
    if not case_items:
        raise AppError(
            f"Linked case {linked_case.case_no} has no RFQ line items to match supplier quote.",
            code="VALIDATION_ERROR",
            status_code=422,
            details={"case_id": linked_case.id},
        )

    # Build lookup maps for matching quote items to rfq_case_items
    case_item_by_id = {ci.id: ci for ci in case_items}
    case_item_by_line = {ci.line_no: ci for ci in case_items}
    prod_ids = {ci.product_cache_id for ci in case_items if ci.product_cache_id is not None}
    prod_map: dict[int, ProductCache] = {}
    if prod_ids:
        for prod in db.execute(select(ProductCache).where(ProductCache.id.in_(prod_ids))).scalars():
            prod_map[prod.id] = prod

    case_item_by_part: dict[str, RfqCaseItem] = {}
    for ci in case_items:
        if ci.raw_part_number:
            case_item_by_part[ci.raw_part_number.strip().upper()] = ci
        if ci.product_cache_id and ci.product_cache_id in prod_map:
            case_item_by_part[prod_map[ci.product_cache_id].part_number.strip().upper()] = ci

    erp_supplier_id, erp_supplier_code, supplier_name = _resolve_supplier_identity(
        db,
        requested_code=payload.erp_supplier_code,
        confirmed=confirmed_sq,
        erp_client=erp_client,
    )

    supplier_quote = db.execute(
        select(SupplierQuote).where(SupplierQuote.document_id == doc.id)
    ).scalar_one_or_none()
    if supplier_quote is None:
        supplier_quote = SupplierQuote(
            case_id=linked_case.id,
            document_id=doc.id,
            erp_supplier_id=erp_supplier_id,
            erp_supplier_code=erp_supplier_code,
            supplier_name=supplier_name,
            currency="USD",
            total_amount=Decimal("0.00"),
            lead_time_days=confirmed_sq.lead_time_days,
            lead_time_text=confirmed_sq.lead_time_text,
            valid_until=confirmed_sq.valid_until,
        )
        db.add(supplier_quote)
        db.flush()
    else:
        supplier_quote.erp_supplier_id = erp_supplier_id
        supplier_quote.erp_supplier_code = erp_supplier_code
        supplier_quote.supplier_name = supplier_name
        supplier_quote.lead_time_days = confirmed_sq.lead_time_days
        supplier_quote.lead_time_text = confirmed_sq.lead_time_text
        supplier_quote.valid_until = confirmed_sq.valid_until

        existing_sq_items = list(
            db.execute(
                select(SupplierQuoteItem).where(
                    SupplierQuoteItem.supplier_quote_id == supplier_quote.id
                )
            ).scalars()
        )
        for old_sqi in existing_sq_items:
            db.delete(old_sqi)
        db.flush()

    total_amount = Decimal("0.00")
    has_origin_mismatch = False
    matched_case_item_ids: set[int] = set()

    for sq_item in confirmed_sq.items:
        target_ci: RfqCaseItem | None = None
        if sq_item.case_item_id is not None:
            target_ci = case_item_by_id.get(sq_item.case_item_id)
            if target_ci is None:
                raise ValidationError(
                    f"case_item_id {sq_item.case_item_id} does not belong to "
                    f"case {linked_case.case_no}.",
                    code="VALIDATION_ERROR",
                    status_code=422,
                    details={"case_item_id": sq_item.case_item_id, "case_id": linked_case.id},
                )
        else:
            part_no_clean = (sq_item.extracted_part_number or "").strip()
            if part_no_clean:
                target_ci = case_item_by_part.get(part_no_clean.upper())
                if target_ci is None:
                    raise ValidationError(
                        f"Supplier quote item line {sq_item.line_no} part number "
                        f"'{part_no_clean}' does not match any RFQ item in case "
                        f"{linked_case.case_no}.",
                        code="PART_NUMBER_MISMATCH",
                        status_code=422,
                        details={
                            "line_no": sq_item.line_no,
                            "extracted_part_number": sq_item.extracted_part_number,
                        },
                    )
            else:
                target_ci = case_item_by_line.get(sq_item.line_no)
                if target_ci is None:
                    raise ValidationError(
                        f"Supplier quote item line {sq_item.line_no} could not be matched to any "
                        f"RFQ item in case {linked_case.case_no}.",
                        code="PART_NUMBER_MISMATCH",
                        status_code=422,
                        details={
                            "line_no": sq_item.line_no,
                            "extracted_part_number": sq_item.extracted_part_number,
                        },
                    )
        if target_ci.id in matched_case_item_ids:
            raise ValidationError(
                f"Multiple supplier quote items mapped to RFQ case item {target_ci.id}.",
                code="VALIDATION_ERROR",
                status_code=422,
                details={"case_item_id": target_ci.id},
            )
        matched_case_item_ids.add(target_ci.id)

        product_cache_id = target_ci.product_cache_id
        if product_cache_id is None and sq_item.extracted_part_number:
            matched_prod = _match_product_by_part_number(db, sq_item.extracted_part_number)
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
                origin_mismatch = bool(quoted_norm and master_norm and quoted_norm != master_norm)

        if origin_mismatch:
            has_origin_mismatch = True

        unit_price = sq_item.unit_price.quantize(DECIMAL_2, rounding=ROUND_HALF_UP)
        line_total = (unit_price * Decimal(sq_item.quantity)).quantize(
            DECIMAL_2, rounding=ROUND_HALF_UP
        )
        total_amount = (total_amount + line_total).quantize(DECIMAL_2, rounding=ROUND_HALF_UP)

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

    procurement_item_ids = {
        ci.id for ci in case_items if ci.fulfillment_source == "PROCUREMENT"
    }
    required_item_ids = procurement_item_ids or {ci.id for ci in case_items}
    supplier_quote.total_amount = total_amount
    supplier_quote.has_origin_mismatch = has_origin_mismatch
    supplier_quote.is_complete_quote = required_item_ids.issubset(matched_case_item_ids)
    db.add(supplier_quote)

    confirmed_sq_dict = confirmed_sq.to_storage_dict()
    confirmed_sq_dict["erp_supplier_id"] = erp_supplier_id
    confirmed_sq_dict["erp_supplier_code"] = erp_supplier_code
    doc.extracted_json = confirmed_sq_dict
    doc.review_status = "CONFIRMED"
    doc.is_uncertain = False
    doc.uncertain_fields = []
    doc.missing_fields = []
    doc.reviewed_by = current_user.id
    doc.reviewed_at = now_utc
    db.add(doc)
    db.commit()
    db.refresh(doc)

    return DocumentReviewResponse(
        document_id=doc.id,
        review_status=doc.review_status,
        case_id=linked_case.id,
        case_no=linked_case.case_no,
        case_status=linked_case.status.value,
        reviewed_by=current_user.id,
        reviewed_at=doc.reviewed_at or now_utc,
    )


@router.get("/{document_id}/download")
def download_document(
    document_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Stream the original uploaded file with a sanitized download filename."""
    doc = db.execute(select(Document).where(Document.id == document_id)).scalar_one_or_none()
    if doc is None:
        raise NotFoundError(
            f"Document {document_id} was not found.",
            details={"document_id": document_id},
        )
    file_path = _resolve_stored_file(doc.storage_path, document_id=doc.id)
    return FileResponse(
        path=file_path,
        media_type=doc.mime_type or "application/octet-stream",
        filename=sanitize_filename(doc.original_filename),
    )
