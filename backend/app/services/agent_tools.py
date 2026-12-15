"""Allowlisted 12-tool registry and execution engine for the TradeFlow AI Agent.

Security & architectural invariants:
- ONLY the exact 12 tools in `ALLOWED_AGENT_TOOLS` may be registered or executed.
- All 11 `FORBIDDEN_HUMAN_ONLY_TOOLS` (and any unknown tool) are immediately logged to
  `agent_tool_calls` with `status='BLOCKED'` and rejected without executing any mutation.
- Every tool input is strictly validated with Pydantic v2 (`extra='forbid'`).
- All pricing, margin, inventory classification, and supplier quote ranking are strictly
  delegated to deterministic Python (`Decimal`) services backed by PostgreSQL.
- Every case status transition passes `is_agent=True, actor_role=None` to
  `validate_case_transition`.
"""

from __future__ import annotations

import difflib
import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from google.genai import types
from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import func, or_, select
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
from app.core.state_machine import TERMINAL_STATES, validate_case_transition
from app.models.agent import AgentRun, AgentToolCall, EmailDraft, PendingClarification
from app.models.cases import Document, RfqCase, RfqCaseItem
from app.models.enums import (
    ALLOWED_AGENT_TOOLS,
    CaseStatus,
    DocumentType,
    QuotationStatus,
    SupplierRfqStatus,
)
from app.models.master import Customer, ProductCache, ProductTradeMeta, User
from app.models.operations import KnowledgeChunk, KnowledgeDocument, SystemSetting
from app.models.procurement import SupplierQuote, SupplierRfq
from app.models.trade_docs import Quotation, QuotationItem
from app.schemas.agent import (
    AnalyzeDocumentToolArgs,
    AskUserToolArgs,
    CalculatePriceToolArgs,
    CheckInventoryToolArgs,
    CompareSupplierQuotesToolArgs,
    CreateCustomerDraftToolArgs,
    CreateQuotationToolArgs,
    DraftEmailToolArgs,
    RequestSupplierQuoteToolArgs,
    SearchCustomerToolArgs,
    SearchKnowledgeToolArgs,
    SearchProductToolArgs,
)
from app.services.comparison_service import compare_supplier_quotes as run_compare_supplier_quotes
from app.services.email_draft_service import create_email_draft
from app.services.erp_client import ErpClient
from app.services.extraction_service import (
    DocumentExtractionService,
    build_gemini_response_schema,
    get_extraction_service,
    is_non_fob_incoterms,
)
from app.services.ocr_service import extract_text_from_file
from app.services.pdf_service import generate_quotation_pdf, generate_srfq_pdf
from app.services.pricing_service import (
    DEFAULT_QUOTATION_VALIDITY_DAYS,
    DEFAULT_SUPPLIER_QUOTE_DUE_DAYS,
    CasePriceCalculation,
    calculate_case_pricing,
    classify_line_inventory,
    format_money,
    format_money_optional,
    generate_quotation_no,
    generate_srfq_no,
    get_setting_int,
    is_postgresql,
    q2,
)
from app.services.rag_service import (
    CLOSEST_DOCUMENT_MIN_SIMILARITY,
    INSUFFICIENT_EVIDENCE_ANSWER,
    EmbeddingDriver,
    count_indexed_knowledge_chunks,
    load_rag_similarity_threshold,
    record_rag_query_audit_log,
    search_knowledge_chunks,
)

logger = logging.getLogger(__name__)

ALLOWED_AGENT_TOOLS_SET: frozenset[str] = frozenset(ALLOWED_AGENT_TOOLS)

# Safe general read-only tools permitted when an agent run has no attached case_id (case_id=None).
# All case-scoped or mutating tools (analyze_document, create_customer_draft, check_inventory,
# request_supplier_quote, compare_supplier_quotes, calculate_price, create_quotation,
# ask_user, draft_email) strictly require an explicitly bound case_id.
UNATTACHED_ALLOWED_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "search_knowledge",
        "search_customer",
        "search_product",
    }
)

FORBIDDEN_HUMAN_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "approve_customer",
        "select_supplier",
        "approve_quotation",
        "reject_quotation",
        "confirm_order",
        "create_purchase_order",
        "register_erp_po",
        "create_commercial_invoice",
        "cancel_case",
        "update_system_settings",
        "send_email",
    }
)

DEFAULT_NEW_CUSTOMER_PAYMENT_TERMS = "30% Advance, 70% Prior to Shipment"
TOOL_TIMEOUT_SECONDS = 30.0
ANALYZE_DOCUMENT_TIMEOUT_SECONDS = 60.0

_BLOCKED_INVENTORY_CASE_STATUSES: frozenset[CaseStatus] = frozenset(
    {
        CaseStatus.QUOTATION_PENDING_APPROVAL,
        CaseStatus.APPROVED,
        CaseStatus.ORDERED,
        CaseStatus.INVOICED,
        CaseStatus.CANCELLED,
    }
)

_TOKEN_SPLIT_RE = re.compile(r"[^a-zA-Z0-9가-힣]+")


@dataclass
class ToolExecutionContext:
    """Runtime dependencies provided to allowlisted agent tools."""

    db: Session
    agent_run: AgentRun
    current_user: User | None
    erp_client: ErpClient
    extraction_service: DocumentExtractionService | None = None
    embedding_driver: EmbeddingDriver | None = None
    tool_timeout_seconds: float = TOOL_TIMEOUT_SECONDS


@dataclass
class ToolExecutionOutcome:
    """Structured result of executing (or blocking) one agent tool step."""

    output: dict[str, Any]
    status: Literal["SUCCESS", "FAILED", "BLOCKED"] = "SUCCESS"
    error_message: str | None = None
    pause_signal: tuple[str, str] | None = None
    stop_signal: tuple[str, str] | None = None
    tool_call: AgentToolCall | None = None


@dataclass(frozen=True)
class RegisteredTool:
    """Metadata and handler for one allowlisted agent tool."""

    name: str
    description: str
    args_schema: type[BaseModel]
    handler: Callable[[ToolExecutionContext, Any], ToolExecutionOutcome]


def _json_safe(value: Any) -> Any:
    """Recursively convert values into JSON-serializable primitives for JSONB audit logs."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return format_money(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return str(value)


def _normalize_alnum(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]", "", value or "").lower()


def _tokenize(value: str) -> set[str]:
    return {tok.lower() for tok in _TOKEN_SPLIT_RE.split(value or "") if len(tok) >= 2}


def _get_case_or_404(db: Session, case_id: int) -> RfqCase:
    case = db.execute(select(RfqCase).where(RfqCase.id == case_id)).scalar_one_or_none()
    if case is None:
        raise NotFoundError(f"RFQ case {case_id} was not found.", details={"case_id": case_id})
    return case


def _get_setting_str(db: Session, key: str, default: str) -> str:
    row = db.execute(select(SystemSetting).where(SystemSetting.key == key)).scalar_one_or_none()
    if row is None or row.value_json is None:
        return default
    text_val = str(row.value_json).strip()
    return text_val if text_val else default


def _index_supplier_entry(
    entry: Any,
    by_code: dict[str, dict[str, Any]],
    by_id: dict[int, dict[str, Any]],
) -> None:
    if not isinstance(entry, dict) or entry.get("is_active", True) is False:
        return
    raw_id = entry.get("erp_supplier_id")
    if raw_id is None:
        raw_id = entry.get("id")
    if not isinstance(raw_id, int) or isinstance(raw_id, bool) or raw_id <= 0:
        return
    raw_code = entry.get("erp_supplier_code") or entry.get("supplier_code")
    code = str(raw_code).strip() if raw_code else None
    name = str(entry.get("supplier_name") or f"Supplier #{raw_id}").strip()
    email = str(entry.get("contact_email") or "").strip() or None
    normalized = {
        "erp_supplier_id": raw_id,
        "erp_supplier_code": code,
        "supplier_name": name,
        "supplier_email": email,
        "lead_time_days": entry.get("lead_time_days"),
        "last_purchase_price": (
            entry.get("last_purchase_price")
            if entry.get("last_purchase_price") is not None
            else entry.get("last_quoted_price")
        ),
    }
    by_id.setdefault(raw_id, normalized)
    if code:
        by_code.setdefault(code.upper(), normalized)


def _resolve_stored_file(storage_path: str, *, document_id: int) -> Path:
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


def _build_versioned_quotation_no(base_quotation_no: str, version: int) -> str:
    root_no = re.sub(r"-v\d+$", "", base_quotation_no.strip())
    if version <= 1:
        return root_no
    return f"{root_no}-v{version}"[:32]


def _quotation_matches_effective(
    *,
    existing: Quotation,
    existing_items: list[QuotationItem],
    incoterms: str,
    port_of_loading: str,
    port_of_discharge: str | None,
    requires_manual_surcharge: bool,
    surcharge_note: str | None,
    surcharge_confirmed: bool,
    payment_terms: str,
    valid_until: date,
    pricing: CasePriceCalculation,
) -> bool:
    if (
        existing.incoterms != incoterms
        or existing.port_of_loading != port_of_loading
        or existing.port_of_discharge != port_of_discharge
        or bool(existing.requires_manual_surcharge) != requires_manual_surcharge
        or q2(existing.surcharge_amount) != pricing.surcharge_amount
        or existing.surcharge_note != surcharge_note
        or bool(existing.surcharge_confirmed) != surcharge_confirmed
        or q2(existing.applied_markup_rate) != pricing.applied_markup_rate
        or existing.payment_terms != payment_terms
        or existing.valid_until != valid_until
        or (existing.delivery_terms or "") != (pricing.delivery_lead_time_text or "")
        or q2(existing.total_cost) != pricing.total_cost
        or q2(existing.total_sell) != pricing.total_sell
        or q2(existing.grand_total) != pricing.grand_total
        or q2(existing.gross_profit) != pricing.gross_profit
        or q2(existing.gross_margin_rate) != pricing.gross_margin_rate
        or q2(existing.min_gross_margin_threshold) != pricing.min_gross_margin_rate
        or bool(existing.is_below_min_margin) != pricing.is_below_min_margin
    ):
        return False

    ordered_existing = sorted(existing_items, key=lambda row: (row.line_no, row.id))
    if len(ordered_existing) != len(pricing.items):
        return False

    for old_item, new_line in zip(ordered_existing, pricing.items, strict=True):
        if (
            old_item.case_item_id != new_line.case_item_id
            or old_item.line_no != new_line.line_no
            or old_item.part_number != new_line.part_number
            or old_item.product_name != new_line.product_name
            or old_item.hs_code != new_line.hs_code
            or old_item.origin_country != new_line.origin_country
            or old_item.fulfillment_source != new_line.fulfillment_source
            or old_item.quantity != new_line.quantity
            or (old_item.unit or "EA") != new_line.unit
            or q2(old_item.unit_cost) != new_line.unit_cost
            or q2(old_item.unit_sell_price) != new_line.unit_sell_price
            or q2(old_item.line_cost) != new_line.line_cost
            or q2(old_item.line_sell) != new_line.line_sell
            or bool(old_item.origin_mismatch_flag) != new_line.origin_mismatch_flag
        ):
            return False
    return True


# ---------------------------------------------------------------------------
# Tool 1: analyze_document
# ---------------------------------------------------------------------------


def _tool_analyze_document(
    ctx: ToolExecutionContext,
    args: AnalyzeDocumentToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    doc = db.execute(select(Document).where(Document.id == args.document_id)).scalar_one_or_none()
    if doc is None:
        raise NotFoundError(
            f"Document {args.document_id} was not found.",
            details={"document_id": args.document_id},
        )
    if ctx.agent_run.case_id is not None and doc.case_id != ctx.agent_run.case_id:
        raise ForbiddenError(
            f"Document {doc.id} (case_id={doc.case_id}) does not belong to bound "
            f"case_id={ctx.agent_run.case_id}.",
            code="CROSS_CASE_ACCESS_BLOCKED",
            details={
                "document_id": doc.id,
                "document_case_id": doc.case_id,
                "bound_case_id": ctx.agent_run.case_id,
            },
        )
    if doc.document_type not in (DocumentType.CUSTOMER_RFQ, DocumentType.SUPPLIER_QUOTE):
        raise ValidationError(
            f"Document type '{doc.document_type.value}' is not supported by analyze_document.",
            code="UNSUPPORTED_DOCUMENT_TYPE",
            status_code=422,
            details={"document_id": doc.id, "document_type": doc.document_type.value},
        )

    if isinstance(doc.extracted_json, dict) and doc.extracted_json:
        return ToolExecutionOutcome(
            output={
                "document_id": doc.id,
                "case_id": doc.case_id,
                "document_type": doc.document_type.value,
                "already_extracted": True,
                "extraction_method": doc.extraction_method,
                "ocr_confidence": format_money_optional(doc.ocr_confidence),
                "is_uncertain": bool(doc.is_uncertain),
                "review_status": doc.review_status,
                "injection_warning": bool(doc.injection_warning),
                "uncertain_fields": list(doc.uncertain_fields or []),
                "missing_fields": list(doc.missing_fields or []),
                "extracted_data": dict(doc.extracted_json),
            }
        )

    file_path = _resolve_stored_file(doc.storage_path, document_id=doc.id)
    ocr_timeout = max(ctx.tool_timeout_seconds, ANALYZE_DOCUMENT_TIMEOUT_SECONDS)
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(
        extract_text_from_file,
        file_path,
        mime_type=doc.mime_type,
        filename=doc.original_filename,
    )
    try:
        ocr_result = future.result(timeout=ocr_timeout)
    except FuturesTimeoutError as exc:
        future.cancel()
        raise ValidationError(
            f"Document OCR/text extraction timed out after {ocr_timeout:.0f}s.",
            code="OCR_TIMEOUT",
            status_code=504,
            details={"document_id": doc.id, "timeout_seconds": ocr_timeout},
        ) from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    extraction_svc = ctx.extraction_service or get_extraction_service()
    doc_type_literal: Literal["CUSTOMER_RFQ", "SUPPLIER_QUOTE"] = (
        "CUSTOMER_RFQ" if doc.document_type == DocumentType.CUSTOMER_RFQ else "SUPPLIER_QUOTE"
    )
    analysis = extraction_svc.analyze(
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
    db.add(doc)
    db.commit()
    db.refresh(doc)

    return ToolExecutionOutcome(
        output={
            "document_id": doc.id,
            "case_id": doc.case_id,
            "document_type": doc.document_type.value,
            "already_extracted": False,
            "extraction_method": doc.extraction_method,
            "ocr_confidence": format_money_optional(doc.ocr_confidence),
            "is_uncertain": bool(doc.is_uncertain),
            "review_status": doc.review_status,
            "injection_warning": bool(doc.injection_warning),
            "uncertain_fields": list(doc.uncertain_fields or []),
            "missing_fields": list(doc.missing_fields or []),
            "extracted_data": dict(doc.extracted_json or {}),
        }
    )


# ---------------------------------------------------------------------------
# Tool 2: search_customer (Read-Only)
# ---------------------------------------------------------------------------


def _serialize_customer_match(customer: Customer, similarity: float) -> dict[str, Any]:
    return {
        "customer_id": customer.id,
        "company_name": customer.company_name,
        "country": customer.country,
        "contact_name": customer.contact_name,
        "contact_email": customer.contact_email,
        "status": customer.status,
        "default_incoterms": customer.default_incoterms,
        "default_payment_terms": customer.default_payment_terms,
        "similarity_score": round(float(similarity), 4),
    }


def _tool_search_customer(
    ctx: ToolExecutionContext,
    args: SearchCustomerToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    q_clean = args.query.strip()
    q_lower = q_clean.lower()

    exact = db.execute(
        select(Customer).where(func.lower(func.trim(Customer.company_name)) == q_lower)
    ).scalar_one_or_none()

    candidates: list[dict[str, Any]] = []
    if is_postgresql(db):
        sim_expr = func.similarity(Customer.company_name, q_clean)
        pattern = f"%{q_clean}%"
        rows = db.execute(
            select(Customer, sim_expr.label("sim"))
            .where(
                or_(
                    Customer.company_name.ilike(pattern),
                    Customer.contact_email.ilike(pattern),
                    sim_expr > 0.25,
                )
            )
            .order_by(sim_expr.desc(), Customer.id.asc())
            .limit(10)
        ).all()
        for cust, sim in rows:
            if exact is not None and cust.id == exact.id:
                continue
            candidates.append(_serialize_customer_match(cust, float(sim or 0.0)))
    else:
        all_customers = list(db.execute(select(Customer).order_by(Customer.id.asc())).scalars())
        q_tokens = _tokenize(q_clean)
        scored: list[tuple[float, Customer]] = []
        for cust in all_customers:
            if exact is not None and cust.id == exact.id:
                continue
            name_lower = cust.company_name.lower()
            seq_ratio = difflib.SequenceMatcher(None, q_lower, name_lower).ratio()
            c_tokens = _tokenize(cust.company_name)
            overlap = (
                len(q_tokens & c_tokens) / max(1, len(q_tokens | c_tokens)) if q_tokens else 0.0
            )
            substring_boost = 0.85 if (q_lower in name_lower or name_lower in q_lower) else 0.0
            score = max(seq_ratio, overlap, substring_boost)
            if score >= 0.45:
                scored.append((score, cust))
        scored.sort(key=lambda item: (-item[0], item[1].id))
        for score, cust in scored[:10]:
            candidates.append(_serialize_customer_match(cust, score))

    exact_payload = _serialize_customer_match(exact, 1.0) if exact is not None else None
    found = exact_payload is not None or len(candidates) > 0
    return ToolExecutionOutcome(
        output={
            "query": q_clean,
            "found": found,
            "exact_match": exact_payload,
            "candidates": candidates,
            "match_count": (1 if exact_payload is not None else 0) + len(candidates),
        }
    )


# ---------------------------------------------------------------------------
# Tool 3: create_customer_draft (HARDCODED status='DRAFT')
# ---------------------------------------------------------------------------


def _tool_create_customer_draft(
    ctx: ToolExecutionContext,
    args: CreateCustomerDraftToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    company_name = args.company_name.strip()
    existing = db.execute(
        select(Customer).where(func.lower(Customer.company_name) == company_name.lower())
    ).scalar_one_or_none()

    created_new = False
    if existing is not None:
        if existing.status == "INACTIVE":
            raise ConflictError(
                f"Customer '{existing.company_name}' already exists with status INACTIVE.",
                code="CUSTOMER_INACTIVE",
                details={"customer_id": existing.id, "status": existing.status},
            )
        customer = existing
    else:
        # Always enforce policy payment terms from system_settings (never LLM-overridable)
        policy_payment_terms = _get_setting_str(
            db,
            "new_customer_default_payment_terms",
            DEFAULT_NEW_CUSTOMER_PAYMENT_TERMS,
        )
        # SECURITY: AI Agent is permanently restricted to status='DRAFT' (ACTIVE impossible).
        customer = Customer(
            company_name=company_name,
            country=args.country.strip() if args.country and args.country.strip() else None,
            contact_name=(
                args.contact_name.strip()
                if args.contact_name and args.contact_name.strip()
                else None
            ),
            contact_email=(
                args.contact_email.strip()
                if args.contact_email and args.contact_email.strip()
                else None
            ),
            default_incoterms="FOB Busan",
            default_payment_terms=policy_payment_terms,
            status="DRAFT",
            is_new_customer=True,
            approved_by=None,
            approved_at=None,
            notes="Created as DRAFT by AI Agent pending MANAGER approval.",
        )
        db.add(customer)
        db.flush()
        created_new = True

    linked_case_id: int | None = None
    effective_case_id = args.case_id or ctx.agent_run.case_id
    if effective_case_id is not None:
        case = _get_case_or_404(db, effective_case_id)
        if case.customer_id is None:
            case.customer_id = customer.id
            if not case.raw_customer_name:
                case.raw_customer_name = customer.company_name
            db.add(case)
            linked_case_id = case.id
        elif case.customer_id == customer.id:
            linked_case_id = case.id

    db.commit()
    db.refresh(customer)

    return ToolExecutionOutcome(
        output={
            "customer_id": customer.id,
            "company_name": customer.company_name,
            "country": customer.country,
            "contact_name": customer.contact_name,
            "contact_email": customer.contact_email,
            "status": customer.status,
            "default_payment_terms": customer.default_payment_terms,
            "created_new": created_new,
            "requires_manager_approval": customer.status != "ACTIVE",
            "linked_case_id": linked_case_id,
        }
    )


# ---------------------------------------------------------------------------
# Tool 4: search_product (Read-Only)
# ---------------------------------------------------------------------------


def _score_product_match(query: str, product: ProductCache) -> float:
    q_clean = query.strip().lower()
    q_norm = _normalize_alnum(query)
    q_tokens = _tokenize(query)

    pn_lower = product.part_number.strip().lower()
    pn_norm = _normalize_alnum(product.part_number)
    name_lower = product.product_name.strip().lower()
    name_norm = _normalize_alnum(product.product_name)
    name_tokens = _tokenize(f"{product.part_number} {product.product_name}")

    if q_clean == pn_lower or (q_norm and q_norm == pn_norm):
        return 1.0

    scores: list[float] = [
        difflib.SequenceMatcher(None, q_clean, pn_lower).ratio(),
        difflib.SequenceMatcher(None, q_clean, name_lower).ratio(),
    ]
    if q_norm and pn_norm:
        scores.append(difflib.SequenceMatcher(None, q_norm, pn_norm).ratio())
        if pn_norm in q_norm or q_norm in pn_norm:
            scores.append(0.88)
    if q_norm and name_norm:
        scores.append(difflib.SequenceMatcher(None, q_norm, name_norm).ratio())
        if q_norm in name_norm or name_norm in q_norm:
            scores.append(0.82)
    if q_tokens and name_tokens:
        jaccard = len(q_tokens & name_tokens) / max(1, len(q_tokens | name_tokens))
        recall = len(q_tokens & name_tokens) / max(1, len(q_tokens))
        scores.append(0.5 * jaccard + 0.5 * recall)

    return min(0.99, max(scores))


def _tool_search_product(
    ctx: ToolExecutionContext,
    args: SearchProductToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    q_clean = args.query.strip()
    q_upper = q_clean.upper()

    rows = list(
        db.execute(
            select(ProductCache, ProductTradeMeta)
            .outerjoin(
                ProductTradeMeta,
                ProductTradeMeta.product_cache_id == ProductCache.id,
            )
            .where(ProductCache.is_active.is_(True))
            .order_by(ProductCache.id.asc())
        ).all()
    )

    pg_sim_by_id: dict[int, float] = {}
    if is_postgresql(db):
        norm_q = _normalize_alnum(q_clean)
        norm_pn = func.regexp_replace(func.lower(ProductCache.part_number), r"[^a-z0-9]", "", "g")
        sim_pn = func.similarity(ProductCache.part_number, q_clean)
        sim_name = func.similarity(ProductCache.product_name, q_clean)
        if norm_q:
            sim_norm = func.similarity(norm_pn, norm_q)
            score_expr = func.greatest(sim_norm, sim_pn, sim_name)
        else:
            score_expr = func.greatest(sim_pn, sim_name)
        for pid, sim_val in db.execute(
            select(ProductCache.id, score_expr).where(ProductCache.is_active.is_(True))
        ).all():
            pg_sim_by_id[int(pid)] = float(sim_val or 0.0)

    exact_match_product: ProductCache | None = None
    ranked: list[tuple[float, ProductCache, ProductTradeMeta | None]] = []
    for prod, meta in rows:
        is_exact = prod.part_number.strip().upper() == q_upper
        if is_exact:
            exact_match_product = prod
            score = 1.0
        else:
            py_score = _score_product_match(q_clean, prod)
            pg_score = pg_sim_by_id.get(prod.id, 0.0)
            score = min(0.99, max(py_score, pg_score))
        if is_exact or score >= 0.30:
            ranked.append((score, prod, meta))

    ranked.sort(key=lambda item: (-item[0], item[1].id))
    candidates: list[dict[str, Any]] = []
    for score, prod, meta in ranked[: args.limit]:
        suppliers = prod.suppliers_json if isinstance(prod.suppliers_json, list) else []
        candidates.append(
            {
                "product_id": prod.id,
                "product_cache_id": prod.id,
                "part_number": prod.part_number,
                "product_name": prod.product_name,
                "unit": prod.unit,
                "manufacturer": prod.manufacturer,
                "hs_code": meta.hs_code if meta else None,
                "origin_country": meta.origin_country if meta else None,
                "similarity_score": round(float(score), 4),
                "suppliers_count": len(suppliers),
            }
        )

    return ToolExecutionOutcome(
        output={
            "query": q_clean,
            "exact_match": exact_match_product is not None,
            "exact_product_cache_id": exact_match_product.id if exact_match_product else None,
            "candidates": candidates,
        }
    )


# ---------------------------------------------------------------------------
# Tool 5: check_inventory (Mock ERP + deterministic classify_line_inventory)
# ---------------------------------------------------------------------------


def _tool_check_inventory(
    ctx: ToolExecutionContext,
    args: CheckInventoryToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    case = _get_case_or_404(db, args.case_id)
    if case.status in _BLOCKED_INVENTORY_CASE_STATUSES:
        raise InvalidStateTransitionError(
            f"Cannot run inventory check while case {case.case_no} is in "
            f"'{case.status.value}' status.",
            details={"case_id": case.id, "current_status": case.status.value},
        )

    case_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case.id)
            .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
        ).scalars()
    )
    if not case_items:
        raise ValidationError(
            f"Case {case.case_no} has no line items to check inventory.",
            code="NO_CASE_ITEMS",
            status_code=422,
            details={"case_id": case.id},
        )

    unmatched_items: list[dict[str, Any]] = []
    matched_product_ids: set[int] = set()
    for ci in case_items:
        if ci.product_cache_id is None:
            unmatched_items.append(
                {
                    "case_item_id": ci.id,
                    "line_no": ci.line_no,
                    "raw_part_number": ci.raw_part_number,
                    "raw_description": ci.raw_product_name,
                    "quantity": ci.quantity,
                }
            )
        else:
            matched_product_ids.add(ci.product_cache_id)

    products_by_id: dict[int, ProductCache] = {}
    if matched_product_ids:
        for prod in db.execute(
            select(ProductCache).where(ProductCache.id.in_(matched_product_ids))
        ).scalars():
            products_by_id[prod.id] = prod

    # Query Mock ERP for every matched product with offline products_cache fallback
    erp_inv_by_product_id: dict[int, tuple[dict[str, Any], bool]] = {}
    triggered_by = ctx.current_user.id if ctx.current_user is not None else None
    for pid, product in products_by_id.items():
        try:
            payload = ctx.erp_client.fetch_and_log_inventory(
                db,
                product=product,
                triggered_by=triggered_by,
            )
            erp_inv_by_product_id[pid] = (payload, False)
        except AppError as exc:
            logger.warning(
                "Mock ERP inventory lookup failed for %s (%s); using offline cache fallback.",
                product.part_number,
                exc.code,
            )
            erp_inv_by_product_id[pid] = (
                {
                    "part_number": product.part_number,
                    "available_qty": 0,
                    "avg_purchase_price": None,
                },
                True,
            )

    # Re-load case items after ERP audit log commits
    fresh_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case.id)
            .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
        ).scalars()
    )

    unregistered_cost_items: list[dict[str, Any]] = []
    no_supplier_items: list[dict[str, Any]] = []
    procurement_items: list[dict[str, Any]] = []
    inventory_items: list[dict[str, Any]] = []
    available_suppliers_by_code: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    used_offline_fallback = False

    for ci in fresh_items:
        if ci.product_cache_id is None or ci.product_cache_id not in products_by_id:
            continue

        product = products_by_id[ci.product_cache_id]
        inv_payload, is_offline = erp_inv_by_product_id[product.id]
        if is_offline:
            used_offline_fallback = True
        available_qty = int(inv_payload.get("available_qty", 0))
        raw_avg_price = inv_payload.get("avg_purchase_price")

        sup_by_code: dict[str, dict[str, Any]] = {}
        sup_by_id: dict[int, dict[str, Any]] = {}
        for entry in list(product.suppliers_json or []):
            _index_supplier_entry(entry, sup_by_code, sup_by_id)
        registered_suppliers = list(sup_by_id.values())
        for sup in registered_suppliers:
            code_key = str(sup.get("erp_supplier_code") or sup["erp_supplier_id"])
            available_suppliers_by_code.setdefault(code_key, sup)

        try:
            classification = classify_line_inventory(
                requested_qty=ci.quantity,
                available_qty=available_qty,
                avg_purchase_price=raw_avg_price,
                part_number=product.part_number,
            )
        except ValidationError as exc:
            if exc.code == "UNREGISTERED_COST":
                ci.erp_available_qty = available_qty
                ci.fulfillment_source = "PENDING"
                ci.confirmed_unit_cost = None
                db.add(ci)
                entry_info = {
                    "case_item_id": ci.id,
                    "line_no": ci.line_no,
                    "part_number": product.part_number,
                    "product_name": product.product_name,
                    "manufacturer": product.manufacturer,
                    "requested_qty": ci.quantity,
                    "erp_available_qty": available_qty,
                    "erp_avg_purchase_price": None,
                    "registered_suppliers": registered_suppliers,
                    "reason": "UNREGISTERED_COST",
                }
                unregistered_cost_items.append(entry_info)
                results.append(
                    {
                        **entry_info,
                        "fulfillment_source": "PENDING",
                        "confirmed_unit_cost": None,
                    }
                )
                continue
            raise

        ci.erp_available_qty = classification.available_qty
        ci.fulfillment_source = classification.fulfillment_source
        ci.confirmed_unit_cost = classification.confirmed_unit_cost
        ci.selected_supplier_id = None
        ci.selected_quote_item_id = None
        db.add(ci)

        item_summary = {
            "case_item_id": ci.id,
            "line_no": ci.line_no,
            "part_number": product.part_number,
            "product_name": product.product_name,
            "manufacturer": product.manufacturer,
            "requested_qty": ci.quantity,
            "erp_available_qty": classification.available_qty,
            "erp_avg_purchase_price": format_money_optional(classification.avg_purchase_price),
            "fulfillment_source": classification.fulfillment_source,
            "confirmed_unit_cost": format_money_optional(classification.confirmed_unit_cost),
            "registered_suppliers": registered_suppliers,
            "has_registered_supplier": len(registered_suppliers) > 0,
        }
        results.append(item_summary)

        if classification.fulfillment_source == "INVENTORY":
            inventory_items.append(item_summary)
        else:
            procurement_items.append(item_summary)
            if not registered_suppliers:
                no_supplier_items.append(item_summary)

    db.commit()

    all_items_in_stock = (
        len(unmatched_items) == 0
        and len(unregistered_cost_items) == 0
        and len(procurement_items) == 0
        and len(inventory_items) == len(fresh_items)
        and len(inventory_items) > 0
    )

    return ToolExecutionOutcome(
        output={
            "case_id": case.id,
            "all_items_in_stock": all_items_in_stock,
            "inventory_item_count": len(inventory_items),
            "procurement_item_count": len(procurement_items),
            "erp_offline_fallback": used_offline_fallback,
            "unmatched_items": unmatched_items,
            "unregistered_cost_items": unregistered_cost_items,
            "no_supplier_items": no_supplier_items,
            "procurement_items": procurement_items,
            "available_suppliers": list(available_suppliers_by_code.values()),
            "results": results,
        }
    )


# ---------------------------------------------------------------------------
# Tool 6: request_supplier_quote (Draft-Only + PAUSE WAITING_SUPPLIER_QUOTES)
# ---------------------------------------------------------------------------


def _tool_request_supplier_quote(
    ctx: ToolExecutionContext,
    args: RequestSupplierQuoteToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    case = _get_case_or_404(db, args.case_id)

    if case.customer_id is None:
        raise ConflictError(
            f"Case {case.case_no} must be linked to an ACTIVE customer before requesting "
            "supplier quotes.",
            code="CUSTOMER_NOT_ACTIVE",
            details={"case_id": case.id, "customer_id": None},
        )
    customer = db.execute(
        select(Customer).where(Customer.id == case.customer_id)
    ).scalar_one_or_none()
    if customer is None or customer.status != "ACTIVE":
        raise ConflictError(
            "Linked customer must be ACTIVE before requesting supplier quotes.",
            code="CUSTOMER_NOT_ACTIVE",
            details={
                "case_id": case.id,
                "customer_id": case.customer_id,
                "customer_status": customer.status if customer else None,
            },
        )

    if case.status not in (
        CaseStatus.RECEIVED,
        CaseStatus.NEEDS_CLARIFICATION,
        CaseStatus.WAITING_SUPPLIER_QUOTES,
    ):
        raise InvalidStateTransitionError(
            f"Cannot create SRFQs while case {case.case_no} is in '{case.status.value}' status.",
            details={"case_id": case.id, "current_status": case.status.value},
        )

    if case.status != CaseStatus.WAITING_SUPPLIER_QUOTES:
        validate_case_transition(
            db,
            case,
            CaseStatus.WAITING_SUPPLIER_QUOTES,
            is_agent=True,
            actor_role=None,
            allow_clarification_to_srfq=True,
        )

    case_items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case.id)
            .order_by(RfqCaseItem.line_no.asc(), RfqCaseItem.id.asc())
        ).scalars()
    )
    procurement_items = [ci for ci in case_items if ci.fulfillment_source == "PROCUREMENT"]
    if not procurement_items:
        raise ConflictError(
            f"Case {case.case_no} has no PROCUREMENT items requiring supplier RFQs.",
            code="NO_PROCUREMENT_ITEMS",
            details={"case_id": case.id},
        )

    prod_ids = {ci.product_cache_id for ci in procurement_items if ci.product_cache_id is not None}
    products_by_id = {
        p.id: p
        for p in db.execute(select(ProductCache).where(ProductCache.id.in_(prod_ids))).scalars()
    }

    target_suppliers: list[tuple[dict[str, Any], list[RfqCaseItem]]] = []
    if args.supplier_codes:
        by_code: dict[str, dict[str, Any]] = {}
        by_id: dict[int, dict[str, Any]] = {}
        for prod in db.execute(select(ProductCache)).scalars():
            for entry in list(prod.suppliers_json or []):
                _index_supplier_entry(entry, by_code, by_id)

        requested_codes = [c.strip().upper() for c in args.supplier_codes if c and c.strip()]
        missing_codes = [c for c in requested_codes if c not in by_code]
        if missing_codes:
            try:
                erp_payload = ctx.erp_client.get_suppliers()
                raw_items = erp_payload.get("items") if isinstance(erp_payload, dict) else None
                if isinstance(raw_items, list):
                    for entry in raw_items:
                        _index_supplier_entry(entry, by_code, by_id)
            except AppError as exc:
                logger.warning("Mock ERP supplier lookup unavailable (%s).", exc.code)

        seen_sup_ids: set[int] = set()
        for code in requested_codes:
            sup_info = by_code.get(code)
            if sup_info is None:
                raise ValidationError(
                    f"Supplier code '{code}' was not found in registered ERP suppliers.",
                    code="SUPPLIER_NOT_FOUND",
                    status_code=422,
                    details={"supplier_code": code},
                )
            if sup_info["erp_supplier_id"] not in seen_sup_ids:
                seen_sup_ids.add(sup_info["erp_supplier_id"])
                target_suppliers.append((sup_info, procurement_items))
    else:
        sup_info_by_id: dict[int, dict[str, Any]] = {}
        sup_items_by_id: dict[int, list[RfqCaseItem]] = {}
        for ci in procurement_items:
            prod = products_by_id.get(ci.product_cache_id) if ci.product_cache_id else None
            if prod is None:
                continue
            for entry in list(prod.suppliers_json or []):
                local_by_code: dict[str, dict[str, Any]] = {}
                local_by_id: dict[int, dict[str, Any]] = {}
                _index_supplier_entry(entry, local_by_code, local_by_id)
                for sid, info in local_by_id.items():
                    sup_info_by_id.setdefault(sid, info)
                    sup_items_by_id.setdefault(sid, []).append(ci)

        if not sup_info_by_id:
            raise ValidationError(
                "No registered suppliers found for the PROCUREMENT items.",
                code="NO_REGISTERED_SUPPLIERS",
                status_code=422,
                details={"case_id": case.id},
            )
        for sid in sorted(sup_info_by_id.keys()):
            target_suppliers.append((sup_info_by_id[sid], sup_items_by_id[sid]))

    if not target_suppliers:
        raise ValidationError(
            "At least one valid supplier is required to generate supplier RFQs.",
            code="NO_SUPPLIERS_SELECTED",
            status_code=422,
            details={"case_id": case.id},
        )

    due_days = args.due_days or get_setting_int(
        db,
        "supplier_quote_due_days",
        DEFAULT_SUPPLIER_QUOTE_DUE_DAYS,
    )
    due_date = date.today() + timedelta(days=due_days)
    user_id = ctx.current_user.id if ctx.current_user is not None else None

    created_srfqs_out: list[dict[str, Any]] = []
    email_draft_ids: list[int] = []

    for sup_info, sup_items in target_suppliers:
        items_snapshot: list[dict[str, object]] = []
        for ci in sup_items:
            prod = products_by_id.get(ci.product_cache_id) if ci.product_cache_id else None
            # Strictly use DB rfq_case_items.quantity (never LLM-supplied quantity)
            items_snapshot.append(
                {
                    "case_item_id": ci.id,
                    "line_no": ci.line_no,
                    "part_number": prod.part_number if prod else (ci.raw_part_number or ""),
                    "product_name": prod.product_name if prod else ci.raw_product_name,
                    "quantity": ci.quantity,
                    "unit": ci.unit,
                }
            )

        srfq = SupplierRfq(
            srfq_no=generate_srfq_no(db),
            case_id=case.id,
            erp_supplier_id=sup_info["erp_supplier_id"],
            erp_supplier_code=sup_info["erp_supplier_code"],
            supplier_name=sup_info["supplier_name"],
            supplier_email=sup_info["supplier_email"],
            status=SupplierRfqStatus.DRAFT.value,
            items_snapshot_json=items_snapshot,
            due_date=due_date,
            created_by=user_id,
        )
        db.add(srfq)
        db.flush()

        draft = create_email_draft(
            db,
            case=case,
            draft_type="SUPPLIER_RFQ",
            srfq=srfq,
            created_by_agent_run_id=ctx.agent_run.id,
            created_by_user_id=user_id,
        )
        email_draft_ids.append(draft.id)

        _, pdf_path = generate_srfq_pdf(srfq=srfq, case=case, persist=True)
        srfq.pdf_storage_path = pdf_path
        db.add(srfq)

        created_srfqs_out.append(
            {
                "srfq_id": srfq.id,
                "srfq_no": srfq.srfq_no,
                "erp_supplier_code": srfq.erp_supplier_code,
                "supplier_name": srfq.supplier_name,
                "status": srfq.status,
                "due_date": srfq.due_date.isoformat() if srfq.due_date else None,
                "pdf_url": f"/api/v1/cases/{case.id}/supplier-rfqs/{srfq.id}/pdf",
            }
        )

    case.status = CaseStatus.WAITING_SUPPLIER_QUOTES
    db.add(case)
    db.commit()

    return ToolExecutionOutcome(
        output={
            "case_id": case.id,
            "created_srfqs": created_srfqs_out,
            "email_draft_ids": email_draft_ids,
            "case_status": case.status.value,
            "stop_reason": "WAITING_SUPPLIER_QUOTES",
            "should_pause_run": True,
        },
        pause_signal=("PAUSED", "WAITING_SUPPLIER_QUOTES"),
    )


# ---------------------------------------------------------------------------
# Tool 7: compare_supplier_quotes (Deterministic, NEVER selects a supplier)
# ---------------------------------------------------------------------------


def _tool_compare_supplier_quotes(
    ctx: ToolExecutionContext,
    args: CompareSupplierQuotesToolArgs,
) -> ToolExecutionOutcome:
    result = run_compare_supplier_quotes(ctx.db, args.case_id)
    quotes = result.get("quotes", [])
    origin_mismatches: list[dict[str, Any]] = []
    for q in quotes:
        for mm in q.get("origin_mismatches", []):
            origin_mismatches.append(
                {
                    "supplier_quote_id": q.get("supplier_quote_id"),
                    "erp_supplier_code": q.get("erp_supplier_code"),
                    "supplier_name": q.get("supplier_name"),
                    **mm,
                }
            )
    top_quote = quotes[0] if quotes else None
    return ToolExecutionOutcome(
        output={
            "case_id": result["case_id"],
            "quote_count": len(quotes),
            "comparison_rule": result["comparison_rule"],
            "recommended_supplier_quote_id": result["recommended_supplier_quote_id"],
            "recommended_erp_supplier_code": result["recommended_erp_supplier_code"],
            "recommended_supplier_name": result["recommended_supplier_name"],
            "recommended_total_cost": top_quote["total_cost"] if top_quote else None,
            "recommended_lead_time_days": top_quote["lead_time_days"] if top_quote else None,
            "has_origin_mismatch": len(origin_mismatches) > 0,
            "origin_mismatches": origin_mismatches,
            "requires_human_selection": True,
            "quotes": quotes,
        }
    )


# ---------------------------------------------------------------------------
# Tool 8: calculate_price (STRICT SINGLE-FIELD DB-backed Decimal pricing)
# ---------------------------------------------------------------------------


def _tool_calculate_price(
    ctx: ToolExecutionContext,
    args: CalculatePriceToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    case = _get_case_or_404(db, args.case_id)
    # Never accept markup_rate or surcharge overrides from AI Agent
    pricing = calculate_case_pricing(db, case.id)
    return ToolExecutionOutcome(
        output={
            "case_id": pricing.case_id,
            "currency": "USD",
            "applied_markup_rate": format_money(pricing.applied_markup_rate),
            "min_gross_margin_rate": format_money(pricing.min_gross_margin_rate),
            "incoterms": case.incoterms,
            "requires_manual_surcharge": bool(case.requires_manual_surcharge),
            "surcharge_amount": format_money(pricing.surcharge_amount),
            "surcharge_confirmed": bool(case.surcharge_confirmed),
            "total_cost": format_money(pricing.total_cost),
            "total_sell": format_money(pricing.total_sell),
            "grand_total": format_money(pricing.grand_total),
            "gross_profit": format_money(pricing.gross_profit),
            "gross_margin_rate": format_money(pricing.gross_margin_rate),
            "is_below_min_margin": bool(pricing.is_below_min_margin),
            "required_approver_role": pricing.required_approver_role,
            "delivery_lead_time_days": pricing.delivery_lead_time_days,
            "delivery_lead_time_text": pricing.delivery_lead_time_text,
            "calculated_items": [
                {
                    "case_item_id": line.case_item_id,
                    "line_no": line.line_no,
                    "part_number": line.part_number,
                    "product_name": line.product_name,
                    "hs_code": line.hs_code,
                    "origin_country": line.origin_country,
                    "fulfillment_source": line.fulfillment_source,
                    "quantity": line.quantity,
                    "unit": line.unit,
                    "unit_cost": format_money(line.unit_cost),
                    "unit_sell_price": format_money(line.unit_sell_price),
                    "line_cost": format_money(line.line_cost),
                    "line_total": format_money(line.line_sell),
                }
                for line in pricing.items
            ],
        }
    )


# ---------------------------------------------------------------------------
# Tool 9: create_quotation (Draft-Only + COMPLETED QUOTATION_CREATED)
# ---------------------------------------------------------------------------


def _tool_create_quotation(
    ctx: ToolExecutionContext,
    args: CreateQuotationToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    case = _get_case_or_404(db, args.case_id)

    if case.customer_id is None:
        raise ConflictError(
            f"Case {case.case_no} must be linked to an ACTIVE customer before creating a "
            "quotation.",
            code="CUSTOMER_NOT_ACTIVE",
            details={"case_id": case.id, "customer_id": None},
        )
    customer = db.execute(
        select(Customer).where(Customer.id == case.customer_id)
    ).scalar_one_or_none()
    if customer is None or customer.status != "ACTIVE":
        raise ConflictError(
            "Linked customer must be ACTIVE before creating a quotation.",
            code="CUSTOMER_NOT_ACTIVE",
            details={
                "case_id": case.id,
                "customer_id": case.customer_id,
                "customer_status": customer.status if customer else None,
            },
        )

    incoterms = (case.incoterms or "FOB Busan").strip()
    requires_manual_surcharge = bool(case.requires_manual_surcharge) or is_non_fob_incoterms(
        incoterms
    )
    if requires_manual_surcharge and not case.surcharge_confirmed:
        raise ConflictError(
            "Non-FOB incoterms require manual surcharge confirmation before creating a quotation. "
            "Call ask_user with clarification_type='INCOTERMS_SURCHARGE'.",
            code="SURCHARGE_NOT_CONFIRMED",
            details={"case_id": case.id, "incoterms": incoterms},
        )

    validate_case_transition(
        db,
        case,
        CaseStatus.QUOTATION_PENDING_APPROVAL,
        is_agent=True,
        actor_role=None,
    )

    # Strictly DB-driven deterministic pricing (NO markup/price/discount overrides)
    pricing = calculate_case_pricing(db, case.id)

    port_of_loading = (case.port_of_loading or "Busan, Republic of Korea").strip()
    port_of_discharge = case.port_of_discharge
    surcharge_note = case.surcharge_note if requires_manual_surcharge else None
    surcharge_confirmed = bool(case.surcharge_confirmed) if requires_manual_surcharge else False

    # Strictly enforce DB-backed payment terms and validity days (never LLM-overridable)
    payment_terms = (customer.default_payment_terms or "T/T 30 days").strip()
    validity_days = get_setting_int(
        db,
        "quotation_validity_days",
        DEFAULT_QUOTATION_VALIDITY_DAYS,
    )
    valid_until = date.today() + timedelta(days=validity_days)

    existing_quotations = list(
        db.execute(
            select(Quotation)
            .where(Quotation.case_id == case.id)
            .order_by(Quotation.version.desc(), Quotation.id.desc())
        ).scalars()
    )
    active_statuses = (
        QuotationStatus.DRAFT.value,
        QuotationStatus.PENDING_APPROVAL.value,
    )
    latest_active = next(
        (q for q in existing_quotations if q.status in active_statuses),
        None,
    )
    if latest_active is not None:
        latest_active_items = list(
            db.execute(
                select(QuotationItem)
                .where(QuotationItem.quotation_id == latest_active.id)
                .order_by(QuotationItem.line_no.asc(), QuotationItem.id.asc())
            ).scalars()
        )
        compare_valid_until = latest_active.valid_until
        if _quotation_matches_effective(
            existing=latest_active,
            existing_items=latest_active_items,
            incoterms=incoterms,
            port_of_loading=port_of_loading,
            port_of_discharge=port_of_discharge,
            requires_manual_surcharge=requires_manual_surcharge,
            surcharge_note=surcharge_note,
            surcharge_confirmed=surcharge_confirmed,
            payment_terms=payment_terms,
            valid_until=compare_valid_until,
            pricing=pricing,
        ):
            if case.status != CaseStatus.QUOTATION_PENDING_APPROVAL:
                case.status = CaseStatus.QUOTATION_PENDING_APPROVAL
                db.add(case)
                db.commit()
            return ToolExecutionOutcome(
                output={
                    "quotation_id": latest_active.id,
                    "quotation_no": latest_active.quotation_no,
                    "version": latest_active.version,
                    "status": latest_active.status,
                    "idempotent_reuse": True,
                    "applied_markup_rate": format_money(latest_active.applied_markup_rate),
                    "total_cost": format_money(latest_active.total_cost),
                    "total_sell": format_money(latest_active.total_sell),
                    "surcharge_amount": format_money(latest_active.surcharge_amount),
                    "grand_total": format_money(latest_active.grand_total),
                    "gross_profit": format_money(latest_active.gross_profit),
                    "gross_margin_rate": format_money(latest_active.gross_margin_rate),
                    "min_gross_margin_rate": format_money(
                        latest_active.min_gross_margin_threshold
                    ),
                    "is_below_min_margin": bool(latest_active.is_below_min_margin),
                    "required_approver_role": (
                        "MANAGER" if latest_active.is_below_min_margin else "STAFF"
                    ),
                    "payment_terms": latest_active.payment_terms,
                    "case_status": case.status.value,
                    "pdf_url": f"/api/v1/quotations/{latest_active.id}/pdf",
                    "run_status": "COMPLETED",
                    "stop_reason": "QUOTATION_CREATED",
                    "should_stop_run": True,
                },
                stop_signal=("COMPLETED", "QUOTATION_CREATED"),
            )

    if existing_quotations:
        for old_q in existing_quotations:
            if old_q.status in active_statuses:
                old_q.status = QuotationStatus.SUPERSEDED.value
                db.add(old_q)
        next_version = max(q.version for q in existing_quotations) + 1
        quotation_no = _build_versioned_quotation_no(
            existing_quotations[0].quotation_no,
            next_version,
        )
    else:
        next_version = 1
        quotation_no = generate_quotation_no(db)

    user_id = ctx.current_user.id if ctx.current_user is not None else None
    quotation = Quotation(
        quotation_no=quotation_no,
        case_id=case.id,
        version=next_version,
        status=QuotationStatus.PENDING_APPROVAL.value,
        currency="USD",
        incoterms=incoterms,
        port_of_loading=port_of_loading,
        port_of_discharge=port_of_discharge,
        delivery_terms=pricing.delivery_lead_time_text,
        payment_terms=payment_terms,
        valid_until=valid_until,
        applied_markup_rate=pricing.applied_markup_rate,
        total_cost=pricing.total_cost,
        total_sell=pricing.total_sell,
        surcharge_amount=pricing.surcharge_amount,
        surcharge_note=surcharge_note,
        grand_total=pricing.grand_total,
        gross_profit=pricing.gross_profit,
        gross_margin_rate=pricing.gross_margin_rate,
        min_gross_margin_threshold=pricing.min_gross_margin_rate,
        is_below_min_margin=pricing.is_below_min_margin,
        requires_manual_surcharge=requires_manual_surcharge,
        surcharge_confirmed=surcharge_confirmed,
        created_by=user_id,
    )
    db.add(quotation)
    db.flush()

    created_items: list[QuotationItem] = []
    for line in pricing.items:
        qi = QuotationItem(
            quotation_id=quotation.id,
            case_item_id=line.case_item_id,
            product_cache_id=line.product_cache_id,
            line_no=line.line_no,
            part_number=line.part_number,
            product_name=line.product_name,
            hs_code=line.hs_code,
            origin_country=line.origin_country,
            fulfillment_source=line.fulfillment_source,
            quantity=line.quantity,
            unit=line.unit,
            unit_cost=line.unit_cost,
            markup_rate=line.markup_rate,
            unit_sell_price=line.unit_sell_price,
            line_cost=line.line_cost,
            line_sell=line.line_sell,
            origin_mismatch_flag=line.origin_mismatch_flag,
        )
        db.add(qi)
        created_items.append(qi)

    _, pdf_path = generate_quotation_pdf(
        quotation=quotation,
        items=created_items,
        case=case,
        customer=customer,
        persist=True,
    )
    quotation.pdf_storage_path = pdf_path
    case.status = CaseStatus.QUOTATION_PENDING_APPROVAL
    db.add_all([quotation, case])
    db.commit()
    db.refresh(quotation)

    return ToolExecutionOutcome(
        output={
            "quotation_id": quotation.id,
            "quotation_no": quotation.quotation_no,
            "version": quotation.version,
            "status": quotation.status,
            "idempotent_reuse": False,
            "applied_markup_rate": format_money(quotation.applied_markup_rate),
            "total_cost": format_money(quotation.total_cost),
            "total_sell": format_money(quotation.total_sell),
            "surcharge_amount": format_money(quotation.surcharge_amount),
            "grand_total": format_money(quotation.grand_total),
            "gross_profit": format_money(quotation.gross_profit),
            "gross_margin_rate": format_money(quotation.gross_margin_rate),
            "min_gross_margin_rate": format_money(quotation.min_gross_margin_threshold),
            "is_below_min_margin": bool(quotation.is_below_min_margin),
            "required_approver_role": pricing.required_approver_role,
            "payment_terms": quotation.payment_terms,
            "case_status": case.status.value,
            "pdf_url": f"/api/v1/quotations/{quotation.id}/pdf",
            "run_status": "COMPLETED",
            "stop_reason": "QUOTATION_CREATED",
            "should_stop_run": True,
        },
        stop_signal=("COMPLETED", "QUOTATION_CREATED"),
    )


# ---------------------------------------------------------------------------
# Tool 10: search_knowledge (knowledge_chunks + system_policy_and_catalog fallback)
# ---------------------------------------------------------------------------

_NEW_CUSTOMER_KEYWORDS: tuple[str, ...] = (
    "신규",
    "거래처",
    "결제",
    "선금",
    "new customer",
    "payment terms",
    "advance",
    "onboarding",
    "등록 지침",
)

_MARGIN_POLICY_KEYWORDS: tuple[str, ...] = (
    "마크업",
    "마진",
    "최저",
    "이익률",
    "예외 승인",
    "markup",
    "margin",
    "gross margin",
    "approval",
    "견적",
)

_LEAD_TIME_POLICY_KEYWORDS: tuple[str, ...] = (
    "납기",
    "버퍼",
    "유효기간",
    "회신 기한",
    "lead time",
    "buffer",
    "validity",
    "due",
)


def _tool_search_knowledge(
    ctx: ToolExecutionContext,
    args: SearchKnowledgeToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    query = args.query.strip()
    q_lower = query.lower()
    q_tokens = _tokenize(query)
    q_norm = _normalize_alnum(query)

    # 1) Real pgvector RAG search when indexed chunks exist AND an embedding driver or
    #    Gemini API key is available. Strictly enforces hallucination blocking (never fabricates
    #    results when 0 chunks meet rag_similarity_threshold).
    indexed_chunk_count = count_indexed_knowledge_chunks(db)
    if indexed_chunk_count > 0 and (
        ctx.embedding_driver is not None or bool(get_settings().gemini_api_key.strip())
    ):
        search_res = search_knowledge_chunks(
            db,
            query=query,
            top_k=args.top_k,
            embedding_driver=ctx.embedding_driver,
        )
        results = [citation.model_dump() for citation in search_res.citations]
        cited_summary = [
            {
                "knowledge_doc_id": c.knowledge_doc_id,
                "document_title": c.document_title,
                "document_name": c.document_name,
                "page_number": c.page_number,
                "similarity_score": c.similarity_score,
            }
            for c in search_res.citations
        ]
        record_rag_query_audit_log(
            db,
            question=query,
            source="AGENT_TOOL",
            user_id=ctx.current_user.id if ctx.current_user is not None else None,
            category_filter=None,
            applied_threshold=search_res.applied_threshold,
            top_similarity=search_res.top_similarity,
            has_sufficient_evidence=bool(results),
            cited_documents=cited_summary,
        )
        rag_output: dict[str, Any] = {
            "query": query,
            "has_sufficient_evidence": bool(results),
            "applied_threshold": search_res.applied_threshold,
            "top_similarity": search_res.top_similarity,
            "matches": results,
            "results": results,
            "source": "pgvector_rag",
        }
        if not results:
            rag_output["message"] = INSUFFICIENT_EVIDENCE_ANSWER
            if (
                search_res.top_similarity is not None
                and search_res.top_similarity >= CLOSEST_DOCUMENT_MIN_SIMILARITY
                and search_res.closest_document_title is not None
            ):
                rag_output["closest_document_title"] = search_res.closest_document_title
                rag_output["closest_document_name"] = search_res.closest_document_name
        return ToolExecutionOutcome(output=rag_output)

    # 2) Lexical fallback over knowledge_chunks (used only when no embedding driver / API key)
    chunk_rows = list(
        db.execute(
            select(KnowledgeChunk, KnowledgeDocument)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.knowledge_document_id)
            .where(KnowledgeDocument.index_status == "INDEXED")
        ).all()
    )
    if chunk_rows:
        scored_chunks: list[tuple[float, KnowledgeChunk, KnowledgeDocument]] = []
        for chunk, kdoc in chunk_rows:
            content_lower = chunk.content.lower()
            c_tokens = _tokenize(f"{kdoc.title} {chunk.content}")
            hits = sum(1 for tok in q_tokens if tok in content_lower or tok in c_tokens)
            ratio = hits / max(1, len(q_tokens)) if q_tokens else 0.0
            if q_lower in content_lower:
                ratio = max(ratio, 0.90)
            if ratio >= 0.35:
                scored_chunks.append((min(0.99, ratio), chunk, kdoc))
        scored_chunks.sort(key=lambda item: (-item[0], item[1].id))
        if scored_chunks:
            matches = [
                {
                    "knowledge_doc_id": kdoc.id,
                    "document_name": kdoc.original_filename,
                    "title": kdoc.title,
                    "page_number": chunk.page_number,
                    "similarity_score": round(float(score), 4),
                    "excerpt": chunk.content[:500],
                    "source": "knowledge_chunks",
                }
                for score, chunk, kdoc in scored_chunks[: args.top_k]
            ]
            record_rag_query_audit_log(
                db,
                question=query,
                source="AGENT_TOOL",
                user_id=ctx.current_user.id if ctx.current_user is not None else None,
                category_filter=None,
                applied_threshold=0.35,
                top_similarity=float(matches[0]["similarity_score"]),
                has_sufficient_evidence=True,
                cited_documents=[
                    {
                        "knowledge_doc_id": m["knowledge_doc_id"],
                        "document_title": m["title"],
                        "document_name": m["document_name"],
                        "page_number": m["page_number"],
                        "similarity_score": m["similarity_score"],
                    }
                    for m in matches
                ],
            )
            return ToolExecutionOutcome(
                output={
                    "query": query,
                    "source": "knowledge_chunks",
                    "has_sufficient_evidence": True,
                    "matches": matches,
                    "results": matches,
                }
            )

    # 2) Deterministic fallback against system_settings & products_cache/product_trade_meta
    fallback_matches: list[dict[str, Any]] = []

    if any(kw in q_lower for kw in _NEW_CUSTOMER_KEYWORDS):
        terms = _get_setting_str(
            db,
            "new_customer_default_payment_terms",
            DEFAULT_NEW_CUSTOMER_PAYMENT_TERMS,
        )
        fallback_matches.append(
            {
                "document_name": "system_settings:new_customer_default_payment_terms",
                "page_number": 1,
                "similarity_score": 0.92,
                "source": "system_policy_and_catalog",
                "setting_key": "new_customer_default_payment_terms",
                "setting_value": terms,
                "excerpt": (
                    f"New overseas customer default payment terms: '{terms}'. "
                    "New customers must be created as DRAFT and approved to ACTIVE by a MANAGER."
                ),
            }
        )

    if any(kw in q_lower for kw in _MARGIN_POLICY_KEYWORDS):
        default_markup = _get_setting_str(db, "default_markup_rate", "25.00")
        min_margin = _get_setting_str(db, "min_gross_margin_rate", "15.00")
        fallback_matches.append(
            {
                "document_name": "system_settings:pricing_and_margin_policy",
                "page_number": 1,
                "similarity_score": 0.90,
                "source": "system_policy_and_catalog",
                "default_markup_rate": default_markup,
                "min_gross_margin_rate": min_margin,
                "excerpt": (
                    f"Default markup rate is {default_markup}%. Minimum gross margin rate is "
                    f"{min_margin}%; quotations below {min_margin}% require MANAGER exception "
                    "approval with an explicit approval comment."
                ),
            }
        )

    if any(kw in q_lower for kw in _LEAD_TIME_POLICY_KEYWORDS):
        buffer_days = get_setting_int(db, "inspection_shipping_buffer_days", 7)
        validity_days = get_setting_int(db, "quotation_validity_days", 30)
        due_days = get_setting_int(db, "supplier_quote_due_days", 5)
        fallback_matches.append(
            {
                "document_name": "system_settings:delivery_and_validity_policy",
                "page_number": 1,
                "similarity_score": 0.85,
                "source": "system_policy_and_catalog",
                "excerpt": (
                    f"Inspection/shipping buffer: {buffer_days} days. "
                    f"Quotation validity: {validity_days} days. "
                    f"Supplier RFQ response due window: {due_days} days."
                ),
            }
        )

    # Product catalog & manufacturer hint lookup
    product_rows = list(
        db.execute(
            select(ProductCache, ProductTradeMeta)
            .outerjoin(
                ProductTradeMeta,
                ProductTradeMeta.product_cache_id == ProductCache.id,
            )
            .where(ProductCache.is_active.is_(True))
            .order_by(ProductCache.id.asc())
        ).all()
    )
    for prod, meta in product_rows:
        pn_lower = prod.part_number.lower()
        pn_norm = _normalize_alnum(prod.part_number)
        searchable = " ".join(
            filter(
                None,
                [
                    prod.part_number,
                    prod.product_name,
                    prod.category,
                    prod.manufacturer,
                    prod.specification,
                ],
            )
        ).lower()
        p_tokens = _tokenize(searchable)

        exact_part_hit = pn_lower in q_lower or (pn_norm and pn_norm in q_norm)
        token_hits = q_tokens & p_tokens
        if exact_part_hit or len(token_hits) >= 2:
            score = 0.95 if exact_part_hit else min(0.88, 0.55 + 0.1 * len(token_hits))
            suppliers = prod.suppliers_json if isinstance(prod.suppliers_json, list) else []
            fallback_matches.append(
                {
                    "document_name": f"product_catalog:{prod.part_number}",
                    "page_number": 1,
                    "similarity_score": round(score, 4),
                    "source": "system_policy_and_catalog",
                    "part_number": prod.part_number,
                    "product_name": prod.product_name,
                    "manufacturer": prod.manufacturer,
                    "hs_code": meta.hs_code if meta else None,
                    "origin_country": meta.origin_country if meta else None,
                    "suppliers_count": len(suppliers),
                    "excerpt": (
                        f"[{prod.part_number}] {prod.product_name} — "
                        f"Manufacturer: {prod.manufacturer or 'Unknown'}, "
                        f"Origin: {meta.origin_country if meta else 'Unknown'}, "
                        f"HS Code: {meta.hs_code if meta else 'N/A'}, "
                        f"Spec: {prod.specification or 'N/A'}, "
                        f"Registered ERP Suppliers: {len(suppliers)}."
                    ),
                }
            )

    fallback_matches.sort(key=lambda m: -float(m.get("similarity_score", 0.0)))
    top_matches = fallback_matches[: args.top_k]
    applied_threshold = load_rag_similarity_threshold(db)

    record_rag_query_audit_log(
        db,
        question=query,
        source="AGENT_TOOL",
        user_id=ctx.current_user.id if ctx.current_user is not None else None,
        category_filter=None,
        applied_threshold=applied_threshold,
        top_similarity=(
            float(top_matches[0]["similarity_score"]) if top_matches else None
        ),
        has_sufficient_evidence=bool(top_matches),
        cited_documents=[
            {
                "document_name": m.get("document_name"),
                "page_number": m.get("page_number"),
                "similarity_score": m.get("similarity_score"),
            }
            for m in top_matches
        ],
    )

    if not top_matches:
        return ToolExecutionOutcome(
            output={
                "query": query,
                "source": "system_policy_and_catalog",
                "has_sufficient_evidence": False,
                "matches": [],
                "results": [],
                "message": INSUFFICIENT_EVIDENCE_ANSWER,
            }
        )

    return ToolExecutionOutcome(
        output={
            "query": query,
            "source": "system_policy_and_catalog",
            "has_sufficient_evidence": True,
            "matches": top_matches,
            "results": top_matches,
        }
    )


# ---------------------------------------------------------------------------
# Tool 11: ask_user (Human Pause Tool -> NEEDS_CLARIFICATION)
# ---------------------------------------------------------------------------


def _tool_ask_user(
    ctx: ToolExecutionContext,
    args: AskUserToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    case = _get_case_or_404(db, args.case_id)

    if args.target_case_item_id is not None:
        item = db.execute(
            select(RfqCaseItem).where(
                RfqCaseItem.id == args.target_case_item_id,
                RfqCaseItem.case_id == case.id,
            )
        ).scalar_one_or_none()
        if item is None:
            raise NotFoundError(
                f"Case item {args.target_case_item_id} was not found for case {case.case_no}.",
                details={"case_id": case.id, "target_case_item_id": args.target_case_item_id},
            )

    if case.status != CaseStatus.NEEDS_CLARIFICATION:
        validate_case_transition(
            db,
            case,
            CaseStatus.NEEDS_CLARIFICATION,
            is_agent=True,
            actor_role=None,
        )
        case.previous_status = case.status
        case.status = CaseStatus.NEEDS_CLARIFICATION
        db.add(case)

    clar = PendingClarification(
        case_id=case.id,
        agent_run_id=ctx.agent_run.id,
        clarification_type=args.clarification_type,
        target_case_item_id=args.target_case_item_id,
        question_text=args.question_text,
        options_json=[_json_safe(opt) for opt in args.options],
        status="PENDING",
    )
    db.add(clar)
    db.commit()
    db.refresh(clar)

    return ToolExecutionOutcome(
        output={
            "clarification_id": clar.id,
            "case_id": case.id,
            "clarification_type": clar.clarification_type,
            "target_case_item_id": clar.target_case_item_id,
            "question_text": clar.question_text,
            "options": list(clar.options_json or []),
            "previous_status": case.previous_status.value if case.previous_status else None,
            "case_status": case.status.value,
            "stop_reason": "NEEDS_CLARIFICATION",
            "should_pause_run": True,
        },
        pause_signal=("PAUSED", "NEEDS_CLARIFICATION"),
    )


# ---------------------------------------------------------------------------
# Tool 12: draft_email (Draft-Only; handles overdue SUPPLIER_REMINDER)
# ---------------------------------------------------------------------------


def _find_overdue_srfqs(db: Session, case_id: int) -> list[SupplierRfq]:
    """Return non-quoted, non-cancelled SRFQs with due_date < today and no linked quote."""
    today = date.today()
    srfqs = list(
        db.execute(
            select(SupplierRfq)
            .where(
                SupplierRfq.case_id == case_id,
                SupplierRfq.status.in_(
                    (
                        SupplierRfqStatus.DRAFT.value,
                        SupplierRfqStatus.SENT_CONFIRMED.value,
                        SupplierRfqStatus.OVERDUE.value,
                    )
                ),
            )
            .order_by(SupplierRfq.id.asc())
        ).scalars()
    )
    if not srfqs:
        return []

    quotes = list(
        db.execute(select(SupplierQuote).where(SupplierQuote.case_id == case_id)).scalars()
    )
    quoted_srfq_ids = {q.supplier_rfq_id for q in quotes if q.supplier_rfq_id is not None}
    quoted_supplier_ids = {q.erp_supplier_id for q in quotes}

    overdue: list[SupplierRfq] = []
    for srfq in srfqs:
        has_quote = (srfq.id in quoted_srfq_ids) or (srfq.erp_supplier_id in quoted_supplier_ids)
        if not has_quote and srfq.due_date is not None and srfq.due_date < today:
            overdue.append(srfq)
    return overdue


def _tool_draft_email(
    ctx: ToolExecutionContext,
    args: DraftEmailToolArgs,
) -> ToolExecutionOutcome:
    db = ctx.db
    case = _get_case_or_404(db, args.case_id)
    if case.status in TERMINAL_STATES:
        raise InvalidStateTransitionError(
            f"Cannot create email drafts for case {case.case_no} in terminal status "
            f"'{case.status.value}'.",
            details={"case_id": case.id, "current_status": case.status.value},
        )

    user_id = ctx.current_user.id if ctx.current_user is not None else None
    srfq: SupplierRfq | None = None
    quotation: Quotation | None = None

    if args.srfq_id is not None:
        srfq = db.execute(
            select(SupplierRfq).where(
                SupplierRfq.id == args.srfq_id,
                SupplierRfq.case_id == case.id,
            )
        ).scalar_one_or_none()
        if srfq is None:
            raise NotFoundError(
                f"Supplier RFQ {args.srfq_id} was not found for case {case.case_no}.",
                details={"case_id": case.id, "srfq_id": args.srfq_id},
            )

    if args.quotation_id is not None:
        quotation = db.execute(
            select(Quotation).where(
                Quotation.id == args.quotation_id,
                Quotation.case_id == case.id,
            )
        ).scalar_one_or_none()
        if quotation is None:
            raise NotFoundError(
                f"Quotation {args.quotation_id} was not found for case {case.case_no}.",
                details={"case_id": case.id, "quotation_id": args.quotation_id},
            )

    overdue_srfq_ids: list[int] = []
    created_drafts: list[EmailDraft] = []
    pause_signal: tuple[str, str] | None = None

    if args.draft_type == "SUPPLIER_REMINDER":
        overdue_srfqs = _find_overdue_srfqs(db, case.id)
        for ov in overdue_srfqs:
            ov.status = SupplierRfqStatus.OVERDUE.value
            db.add(ov)
            overdue_srfq_ids.append(ov.id)

        if srfq is not None:
            if srfq.id not in overdue_srfq_ids and srfq.status in (
                SupplierRfqStatus.DRAFT.value,
                SupplierRfqStatus.SENT_CONFIRMED.value,
            ):
                if srfq.due_date is not None and srfq.due_date < date.today():
                    srfq.status = SupplierRfqStatus.OVERDUE.value
                    db.add(srfq)
                    overdue_srfq_ids.append(srfq.id)
            draft = create_email_draft(
                db,
                case=case,
                draft_type="SUPPLIER_REMINDER",
                srfq=srfq,
                created_by_agent_run_id=ctx.agent_run.id,
                created_by_user_id=user_id,
                notes=args.custom_note,
            )
            created_drafts.append(draft)
        elif overdue_srfqs:
            for ov in overdue_srfqs:
                draft = create_email_draft(
                    db,
                    case=case,
                    draft_type="SUPPLIER_REMINDER",
                    srfq=ov,
                    created_by_agent_run_id=ctx.agent_run.id,
                    created_by_user_id=user_id,
                    notes=args.custom_note,
                )
                created_drafts.append(draft)
        else:
            latest_srfq = db.execute(
                select(SupplierRfq)
                .where(SupplierRfq.case_id == case.id)
                .order_by(SupplierRfq.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            draft = create_email_draft(
                db,
                case=case,
                draft_type="SUPPLIER_REMINDER",
                srfq=latest_srfq,
                created_by_agent_run_id=ctx.agent_run.id,
                created_by_user_id=user_id,
                notes=args.custom_note,
            )
            created_drafts.append(draft)

        # Scenario 4: NEVER transition to NEEDS_CLARIFICATION; keep WAITING_SUPPLIER_QUOTES
        if case.status == CaseStatus.WAITING_SUPPLIER_QUOTES:
            pause_signal = ("PAUSED", "WAITING_SUPPLIER_QUOTES")
    else:
        draft = create_email_draft(
            db,
            case=case,
            draft_type=args.draft_type,
            srfq=srfq,
            quotation=quotation,
            created_by_agent_run_id=ctx.agent_run.id,
            created_by_user_id=user_id,
            notes=args.custom_note,
        )
        created_drafts.append(draft)

    db.commit()
    for d in created_drafts:
        db.refresh(d)

    primary = created_drafts[0]
    output: dict[str, Any] = {
        "email_draft_id": primary.id,
        "email_draft_ids": [d.id for d in created_drafts],
        "draft_type": primary.draft_type,
        "recipient_name": primary.recipient_name,
        "recipient_email": primary.recipient_email,
        "subject": primary.subject,
        "body": primary.body,
        "overdue_srfq_ids": overdue_srfq_ids,
        "case_status": case.status.value,
        "status": "DRAFT_ONLY",
        "external_send_supported": False,
    }
    if pause_signal is not None:
        output["should_pause_run"] = True
        output["stop_reason"] = pause_signal[1]
    return ToolExecutionOutcome(output=output, pause_signal=pause_signal)


# ---------------------------------------------------------------------------
# Exact 12-Tool Allowlist Registry
# ---------------------------------------------------------------------------

TOOL_REGISTRY: dict[str, RegisteredTool] = {
    "analyze_document": RegisteredTool(
        name="analyze_document",
        description=(
            "Inspect or extract structured fields from an uploaded CUSTOMER_RFQ or "
            "SUPPLIER_QUOTE document using OCR and tool-disabled Gemini extraction."
        ),
        args_schema=AnalyzeDocumentToolArgs,
        handler=_tool_analyze_document,
    ),
    "search_customer": RegisteredTool(
        name="search_customer",
        description=(
            "Read-only exact and fuzzy search for an overseas customer in TradeFlow DB."
        ),
        args_schema=SearchCustomerToolArgs,
        handler=_tool_search_customer,
    ),
    "create_customer_draft": RegisteredTool(
        name="create_customer_draft",
        description=(
            "Create a new overseas customer record strictly in DRAFT status (pending MANAGER "
            "approval) applying system_settings new_customer_default_payment_terms if omitted."
        ),
        args_schema=CreateCustomerDraftToolArgs,
        handler=_tool_create_customer_draft,
    ),
    "search_product": RegisteredTool(
        name="search_product",
        description=(
            "Read-only exact and similarity-ranked search on products_cache and trade metadata."
        ),
        args_schema=SearchProductToolArgs,
        handler=_tool_search_product,
    ),
    "check_inventory": RegisteredTool(
        name="check_inventory",
        description=(
            "Check real-time Mock ERP inventory for all matched case items and classify each line "
            "as INVENTORY or PROCUREMENT (no partial shipment). Reports unmatched, unregistered "
            "cost, and zero-supplier items."
        ),
        args_schema=CheckInventoryToolArgs,
        handler=_tool_check_inventory,
    ),
    "request_supplier_quote": RegisteredTool(
        name="request_supplier_quote",
        description=(
            "Generate Supplier RFQ drafts, PDFs, and English email drafts for PROCUREMENT items, "
            "transition case to WAITING_SUPPLIER_QUOTES, and pause the agent run."
        ),
        args_schema=RequestSupplierQuoteToolArgs,
        handler=_tool_request_supplier_quote,
    ),
    "compare_supplier_quotes": RegisteredTool(
        name="compare_supplier_quotes",
        description=(
            "Deterministically rank uploaded supplier quotes by completeness, lowest total cost, "
            "and shortest lead time, flagging origin mismatches. Never selects a supplier."
        ),
        args_schema=CompareSupplierQuotesToolArgs,
        handler=_tool_compare_supplier_quotes,
    ),
    "calculate_price": RegisteredTool(
        name="calculate_price",
        description=(
            "Deterministically calculate USD unit sell prices, totals, gross profit, gross margin "
            "rate, and low-margin flag using ONLY DB costs, quantities, and system_settings. "
            "Accepts ONLY case_id."
        ),
        args_schema=CalculatePriceToolArgs,
        handler=_tool_calculate_price,
    ),
    "create_quotation": RegisteredTool(
        name="create_quotation",
        description=(
            "Create a PENDING_APPROVAL English customer quotation draft and PDF from deterministic "
            "DB pricing, transition case to QUOTATION_PENDING_APPROVAL, and complete the run."
        ),
        args_schema=CreateQuotationToolArgs,
        handler=_tool_create_quotation,
    ),
    "search_knowledge": RegisteredTool(
        name="search_knowledge",
        description=(
            "Search internal policy documents, guidelines, and product catalog metadata for "
            "payment terms, margin rules, or manufacturer hints."
        ),
        args_schema=SearchKnowledgeToolArgs,
        handler=_tool_search_knowledge,
    ),
    "ask_user": RegisteredTool(
        name="ask_user",
        description=(
            "Create a PendingClarification for human intervention, preserve previous_status, "
            "transition case to NEEDS_CLARIFICATION, and pause the agent run."
        ),
        args_schema=AskUserToolArgs,
        handler=_tool_ask_user,
    ),
    "draft_email": RegisteredTool(
        name="draft_email",
        description=(
            "Generate an English email draft (SUPPLIER_RFQ, SUPPLIER_REMINDER, "
            "CUSTOMER_QUOTATION_REPLY, CLARIFICATION_REQUEST). For SUPPLIER_REMINDER, marks "
            "overdue SRFQs as OVERDUE while keeping WAITING_SUPPLIER_QUOTES. Never sends emails."
        ),
        args_schema=DraftEmailToolArgs,
        handler=_tool_draft_email,
    ),
}

# Hard boot-time invariants enforcing exact 12-tool allowlist and human-only exclusion
assert set(TOOL_REGISTRY.keys()) == ALLOWED_AGENT_TOOLS_SET, (
    f"TOOL_REGISTRY must match ALLOWED_AGENT_TOOLS exactly: "
    f"{set(TOOL_REGISTRY.keys()) ^ ALLOWED_AGENT_TOOLS_SET}"
)
assert set(TOOL_REGISTRY.keys()).isdisjoint(FORBIDDEN_HUMAN_ONLY_TOOLS), (
    "Forbidden human-only tool accidentally registered in TOOL_REGISTRY!"
)


assert UNATTACHED_ALLOWED_TOOL_NAMES.issubset(ALLOWED_AGENT_TOOLS_SET), (
    "UNATTACHED_ALLOWED_TOOL_NAMES must be a subset of ALLOWED_AGENT_TOOLS!"
)


def build_gemini_tool_declarations(
    *,
    case_bound: bool = True,
) -> list[types.FunctionDeclaration]:
    """Build Gemini FunctionDeclaration objects for allowlisted tools.

    When `case_bound=False` (unattached `case_id=None` runs), only general read-only
    tools in `UNATTACHED_ALLOWED_TOOL_NAMES` are exposed to the model.
    """
    declarations: list[types.FunctionDeclaration] = []
    for tool_name in ALLOWED_AGENT_TOOLS:
        if not case_bound and tool_name not in UNATTACHED_ALLOWED_TOOL_NAMES:
            continue
        spec = TOOL_REGISTRY[tool_name]
        declarations.append(
            types.FunctionDeclaration(
                name=spec.name,
                description=spec.description,
                parameters_json_schema=build_gemini_response_schema(spec.args_schema),
            )
        )
    return declarations


def _parse_int_id(value: Any) -> int | None:
    """Parse an integer entity ID strictly, rejecting booleans and non-integer strings."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped and (
            stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit())
        ):
            return int(stripped)
    return None


def _format_pydantic_validation_error(exc: PydanticValidationError) -> str:
    """Format Pydantic validation errors cleanly without external documentation URLs."""
    parts: list[str] = []
    for err in exc.errors():
        loc_tuple = err.get("loc", ())
        loc = ".".join(str(part) for part in loc_tuple) or "input"
        msg = str(err.get("msg", "Invalid value"))
        parts.append(f"{loc}: {msg}")
    return "; ".join(parts) if parts else "Invalid input arguments."


def _check_case_scope_violation(
    db: Session,
    bound_case_id: int | None,
    tool_name: str,
    args_dict: dict[str, Any],
) -> str | None:
    """Verify case_id and child entity IDs belong to bound_case_id when case-bound."""
    if bound_case_id is None:
        return None

    if "case_id" in args_dict and args_dict["case_id"] is not None:
        parsed_case_id = _parse_int_id(args_dict["case_id"])
        if parsed_case_id is None or parsed_case_id != bound_case_id:
            return (
                f"Cross-case access blocked: tool '{tool_name}' targeted "
                f"case_id={args_dict['case_id']!r}, but this agent run is bound to "
                f"case_id={bound_case_id}."
            )

    if tool_name == "analyze_document" and args_dict.get("document_id") is not None:
        raw_doc_id = args_dict["document_id"]
        if isinstance(raw_doc_id, bool):
            return (
                f"Cross-case access blocked: tool '{tool_name}' passed invalid boolean "
                f"document_id={raw_doc_id!r} for bound case_id={bound_case_id}."
            )
        doc_id = _parse_int_id(raw_doc_id)
        if doc_id is not None and doc_id >= 1:
            doc_row = db.execute(
                select(Document.id, Document.case_id).where(Document.id == doc_id)
            ).one_or_none()
            if doc_row is not None and doc_row[1] != bound_case_id:
                return (
                    f"Cross-case access blocked: document {doc_id} (case_id={doc_row[1]}) "
                    f"does not belong to bound case_id={bound_case_id}."
                )

    if tool_name == "ask_user" and args_dict.get("target_case_item_id") is not None:
        raw_item_id = args_dict["target_case_item_id"]
        if isinstance(raw_item_id, bool):
            return (
                f"Cross-case access blocked: tool '{tool_name}' passed invalid boolean "
                f"target_case_item_id={raw_item_id!r} for bound case_id={bound_case_id}."
            )
        item_id = _parse_int_id(raw_item_id)
        if item_id is not None and item_id >= 1:
            item_row = db.execute(
                select(RfqCaseItem.id, RfqCaseItem.case_id).where(RfqCaseItem.id == item_id)
            ).one_or_none()
            if item_row is not None and item_row[1] != bound_case_id:
                return (
                    f"Cross-case access blocked: case item {item_id} (case_id={item_row[1]}) "
                    f"does not belong to bound case_id={bound_case_id}."
                )

    if tool_name == "draft_email":
        if args_dict.get("srfq_id") is not None:
            raw_srfq_id = args_dict["srfq_id"]
            if isinstance(raw_srfq_id, bool):
                return (
                    f"Cross-case access blocked: tool '{tool_name}' passed invalid boolean "
                    f"srfq_id={raw_srfq_id!r} for bound case_id={bound_case_id}."
                )
            srfq_id = _parse_int_id(raw_srfq_id)
            if srfq_id is not None and srfq_id >= 1:
                srfq_row = db.execute(
                    select(SupplierRfq.id, SupplierRfq.case_id).where(SupplierRfq.id == srfq_id)
                ).one_or_none()
                if srfq_row is not None and srfq_row[1] != bound_case_id:
                    return (
                        f"Cross-case access blocked: supplier RFQ {srfq_id} "
                        f"(case_id={srfq_row[1]}) does not belong to bound "
                        f"case_id={bound_case_id}."
                    )

        if args_dict.get("quotation_id") is not None:
            raw_quo_id = args_dict["quotation_id"]
            if isinstance(raw_quo_id, bool):
                return (
                    f"Cross-case access blocked: tool '{tool_name}' passed invalid boolean "
                    f"quotation_id={raw_quo_id!r} for bound case_id={bound_case_id}."
                )
            quo_id = _parse_int_id(raw_quo_id)
            if quo_id is not None and quo_id >= 1:
                quo_row = db.execute(
                    select(Quotation.id, Quotation.case_id).where(Quotation.id == quo_id)
                ).one_or_none()
                if quo_row is not None and quo_row[1] != bound_case_id:
                    return (
                        f"Cross-case access blocked: quotation {quo_id} "
                        f"(case_id={quo_row[1]}) does not belong to bound "
                        f"case_id={bound_case_id}."
                    )

    return None


def _record_blocked_tool_call(
    ctx: ToolExecutionContext,
    *,
    step_no: int,
    tool_name: str,
    safe_args: Any,
    err_msg: str,
    started: float,
    code: str | None = None,
) -> ToolExecutionOutcome:
    duration_ms = max(0, int((time.perf_counter() - started) * 1000))
    blocked_output: dict[str, Any] = {
        "blocked": True,
        "tool_name": tool_name,
        "error": err_msg,
    }
    if code:
        blocked_output["code"] = code
    tc = AgentToolCall(
        agent_run_id=ctx.agent_run.id,
        step_no=step_no,
        tool_name=tool_name[:64],
        input_args_json=safe_args,
        output_result_json=blocked_output,
        status="BLOCKED",
        error_message=err_msg,
        duration_ms=duration_ms,
    )
    ctx.db.add(tc)
    ctx.db.commit()
    ctx.db.refresh(tc)
    return ToolExecutionOutcome(
        output=blocked_output,
        status="BLOCKED",
        error_message=err_msg,
        tool_call=tc,
    )


def execute_agent_tool(
    ctx: ToolExecutionContext,
    *,
    step_no: int,
    tool_name: str,
    raw_args: dict[str, Any] | None,
) -> ToolExecutionOutcome:
    """Validate, execute, and permanently audit one agent tool call step.

    Non-allowlisted / forbidden human-only tools and cross-case scope violations
    are immediately persisted with `status='BLOCKED'` and never execute any
    business logic or DB mutation.
    """
    started = time.perf_counter()
    args_dict = dict(raw_args) if isinstance(raw_args, dict) else {}
    safe_args = _json_safe(args_dict)
    run_id = ctx.agent_run.id

    # 1. Strict allowlist enforcement (permanently blocks all 11 forbidden human-only tools)
    if tool_name not in TOOL_REGISTRY:
        if tool_name in FORBIDDEN_HUMAN_ONLY_TOOLS:
            err_msg = (
                f"Tool '{tool_name}' is permanently forbidden for AI Agent "
                "(human-only authenticated endpoint)."
            )
        else:
            err_msg = f"Tool '{tool_name}' is not in the 12-tool AI Agent allowlist."

        return _record_blocked_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            safe_args=safe_args,
            err_msg=err_msg,
            started=started,
        )

    # 1b. Unattached (case_id=None) runs may ONLY invoke safe general read-only tools
    if ctx.agent_run.case_id is None and tool_name not in UNATTACHED_ALLOWED_TOOL_NAMES:
        allowed_list = ", ".join(sorted(UNATTACHED_ALLOWED_TOOL_NAMES))
        err_msg = (
            f"Tool '{tool_name}' requires an explicitly attached case_id; "
            f"unattached agent runs are restricted to general read-only tools ({allowed_list})."
        )
        return _record_blocked_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            safe_args=safe_args,
            err_msg=err_msg,
            started=started,
            code="CASE_CONTEXT_REQUIRED",
        )

    # 2. Cross-case ownership & scope enforcement before validation/handler execution
    scope_violation = _check_case_scope_violation(
        ctx.db,
        ctx.agent_run.case_id,
        tool_name,
        args_dict,
    )
    if scope_violation is not None:
        return _record_blocked_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            safe_args=safe_args,
            err_msg=scope_violation,
            started=started,
            code="CROSS_CASE_ACCESS_BLOCKED",
        )

    spec = TOOL_REGISTRY[tool_name]

    # 3. Strict Pydantic v2 argument validation (extra='forbid')
    try:
        validated_args = spec.args_schema.model_validate(args_dict)
    except PydanticValidationError as exc:
        duration_ms = max(0, int((time.perf_counter() - started) * 1000))
        formatted_err = _format_pydantic_validation_error(exc)
        err_msg = f"Invalid arguments for tool '{tool_name}': {formatted_err}"
        failed_output: dict[str, Any] = {
            "error": err_msg,
            "code": "INVALID_TOOL_ARGS",
            "tool_name": tool_name,
        }
        tc = AgentToolCall(
            agent_run_id=run_id,
            step_no=step_no,
            tool_name=tool_name,
            input_args_json=safe_args,
            output_result_json=failed_output,
            status="FAILED",
            error_message=err_msg,
            duration_ms=duration_ms,
        )
        ctx.db.add(tc)
        ctx.db.commit()
        ctx.db.refresh(tc)
        return ToolExecutionOutcome(
            output=failed_output,
            status="FAILED",
            error_message=err_msg,
            tool_call=tc,
        )

    # 3b. Re-verify cross-case scope AFTER Pydantic coercion (blocks 2.0, "+2", etc.)
    post_val_violation = _check_case_scope_violation(
        ctx.db,
        ctx.agent_run.case_id,
        tool_name,
        validated_args.model_dump(),
    )
    if post_val_violation is not None:
        return _record_blocked_tool_call(
            ctx,
            step_no=step_no,
            tool_name=tool_name,
            safe_args=safe_args,
            err_msg=post_val_violation,
            started=started,
            code="CROSS_CASE_ACCESS_BLOCKED",
        )

    # 4. Execute allowlisted tool handler with per-tool timeout budget
    previous_timeout = ctx.tool_timeout_seconds
    step_timeout = (
        ANALYZE_DOCUMENT_TIMEOUT_SECONDS
        if tool_name == "analyze_document"
        else TOOL_TIMEOUT_SECONDS
    )
    ctx.tool_timeout_seconds = step_timeout
    try:
        outcome = spec.handler(ctx, validated_args)
    except AppError as exc:
        ctx.db.rollback()
        duration_ms = max(0, int((time.perf_counter() - started) * 1000))
        failed_output = {
            "error": exc.message,
            "code": exc.code,
            "details": _json_safe(exc.details),
        }
        tc = AgentToolCall(
            agent_run_id=run_id,
            step_no=step_no,
            tool_name=tool_name,
            input_args_json=safe_args,
            output_result_json=failed_output,
            status="FAILED",
            error_message=exc.message,
            duration_ms=duration_ms,
        )
        ctx.db.add(tc)
        ctx.db.commit()
        ctx.db.refresh(tc)
        return ToolExecutionOutcome(
            output=failed_output,
            status="FAILED",
            error_message=exc.message,
            tool_call=tc,
        )
    except Exception:
        logger.exception("Unexpected error executing agent tool '%s'", tool_name)
        ctx.db.rollback()
        duration_ms = max(0, int((time.perf_counter() - started) * 1000))
        err_msg = f"Tool '{tool_name}' failed due to an internal error."
        failed_output = {
            "error": err_msg,
            "code": "TOOL_EXECUTION_ERROR",
        }
        tc = AgentToolCall(
            agent_run_id=run_id,
            step_no=step_no,
            tool_name=tool_name,
            input_args_json=safe_args,
            output_result_json=failed_output,
            status="FAILED",
            error_message=err_msg,
            duration_ms=duration_ms,
        )
        ctx.db.add(tc)
        ctx.db.commit()
        ctx.db.refresh(tc)
        return ToolExecutionOutcome(
            output=failed_output,
            status="FAILED",
            error_message=err_msg,
            tool_call=tc,
        )
    finally:
        ctx.tool_timeout_seconds = previous_timeout

    duration_ms = max(0, int((time.perf_counter() - started) * 1000))
    if duration_ms > int(step_timeout * 1000):
        logger.warning(
            "Agent tool '%s' exceeded timeout budget (%dms > %.0fs)",
            tool_name,
            duration_ms,
            step_timeout,
        )
    safe_output = _json_safe(outcome.output)
    tc = AgentToolCall(
        agent_run_id=run_id,
        step_no=step_no,
        tool_name=tool_name,
        input_args_json=safe_args,
        output_result_json=safe_output,
        status=outcome.status,
        error_message=outcome.error_message,
        duration_ms=duration_ms,
    )
    ctx.db.add(tc)
    ctx.db.commit()
    ctx.db.refresh(tc)
    outcome.tool_call = tc
    return outcome
