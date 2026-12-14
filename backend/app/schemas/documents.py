"""Pydantic v2 schemas for document upload, OCR/AI analysis, listing, and human review."""

from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.extraction_service import is_non_fob_incoterms, sanitize_text

UploadDocumentType = Literal["CUSTOMER_RFQ", "SUPPLIER_QUOTE"]
ReviewStatus = Literal["PENDING_REVIEW", "CONFIRMED"]
DECIMAL_2 = Decimal("0.01")


def format_decimal_2_optional(value: Decimal | None) -> str | None:
    """Serialize Decimal as fixed 2-decimal string (e.g., '100.00') or None."""
    if value is None:
        return None
    return f"{Decimal(str(value)).quantize(DECIMAL_2, rounding=ROUND_HALF_UP):.2f}"


class DocumentUploadResponse(BaseModel):
    """Canonical response DTO for POST /api/v1/documents/upload (201 Created)."""

    document_id: int
    file_name: str
    file_hash_sha256: str
    document_type: str
    extraction_method: str | None = None
    ocr_confidence: str | None = None
    is_uncertain: bool
    review_status: str
    case_id: int | None = None
    case_no: str | None = None
    extracted_data: dict[str, Any] | None = None
    uncertain_fields: list[dict[str, Any]] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    unmatched_part_numbers: list[str] = Field(default_factory=list)
    injection_warning: bool
    created_at: datetime


class DocumentListItem(DocumentUploadResponse):
    """Summary row for GET /api/v1/documents paginated list."""

    mime_type: str
    file_size_bytes: int
    reviewed_by: int | None = None
    reviewed_at: datetime | None = None
    uploaded_by: int | None = None


class DocumentListResponse(BaseModel):
    """Paginated response envelope for GET /api/v1/documents."""

    items: list[DocumentListItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class DocumentDetailResponse(DocumentListItem):
    """Full document inspection response including raw_text for GET/POST analyze."""

    raw_text: str | None = None
    updated_at: datetime


# ---------------------------------------------------------------------------
# Strict Human Review Confirmation Schemas (extra="forbid")
# ---------------------------------------------------------------------------


class CustomerRfqItemConfirmed(BaseModel):
    """Human-confirmed customer RFQ line item."""

    model_config = ConfigDict(extra="forbid")

    line_no: int = Field(ge=1)
    raw_description: str = Field(min_length=1, max_length=255)
    extracted_part_number: str | None = Field(default=None, max_length=100)
    quantity: int = Field(gt=0)
    unit: str = Field(default="EA", min_length=1, max_length=20)

    @field_validator("raw_description", mode="before")
    @classmethod
    def _clean_desc(cls, value: Any) -> str:
        cleaned = sanitize_text(str(value) if value is not None else "", max_length=255)
        if not cleaned:
            raise ValueError("raw_description must not be empty.")
        return cleaned

    @field_validator("extracted_part_number", mode="before")
    @classmethod
    def _clean_part_no(cls, value: Any) -> str | None:
        return sanitize_text(value, max_length=100)

    @field_validator("unit", mode="before")
    @classmethod
    def _clean_unit(cls, value: Any) -> str:
        cleaned = sanitize_text(value, max_length=20)
        return cleaned.upper() if cleaned else "EA"


class CustomerRfqConfirmedData(BaseModel):
    """Human-confirmed structured data for a CUSTOMER_RFQ document."""

    model_config = ConfigDict(extra="forbid")

    customer_name: str | None = Field(default=None, max_length=200)
    contact_email: str | None = Field(default=None, max_length=255)
    incoterms: str | None = Field(default=None, max_length=50)
    port_of_discharge: str | None = Field(default=None, max_length=100)
    requested_delivery_text: str | None = Field(default=None, max_length=200)
    requested_delivery_days: int | None = Field(default=None, gt=0)
    requires_manual_surcharge: bool | None = None
    items: list[CustomerRfqItemConfirmed] = Field(min_length=1)

    @field_validator(
        "customer_name",
        "contact_email",
        "incoterms",
        "port_of_discharge",
        "requested_delivery_text",
        mode="before",
    )
    @classmethod
    def _clean_optional_str(cls, value: Any) -> str | None:
        return sanitize_text(value, max_length=255)

    @model_validator(mode="after")
    def _validate_unique_line_numbers(self) -> CustomerRfqConfirmedData:
        seen: set[int] = set()
        for item in self.items:
            if item.line_no in seen:
                raise ValueError(f"Duplicate line_no {item.line_no} in confirmed items.")
            seen.add(item.line_no)
        return self

    def to_storage_dict(self) -> dict[str, Any]:
        """Serialize confirmed RFQ payload with deterministic surcharge evaluation."""
        data = self.model_dump(mode="json")
        data["requires_manual_surcharge"] = is_non_fob_incoterms(self.incoterms)
        return data


class SupplierQuoteItemConfirmed(BaseModel):
    """Human-confirmed supplier quotation line item."""

    model_config = ConfigDict(extra="forbid")

    line_no: int = Field(ge=1)
    case_item_id: int | None = Field(default=None, gt=0)
    raw_description: str = Field(min_length=1, max_length=255)
    extracted_part_number: str | None = Field(default=None, max_length=100)
    quantity: int = Field(gt=0)
    unit_price: Decimal = Field(gt=Decimal("0"), le=Decimal("9999999999.99"))
    quoted_origin: str | None = Field(default=None, max_length=100)
    lead_time_days: int | None = Field(default=None, gt=0)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("raw_description", mode="before")
    @classmethod
    def _clean_desc(cls, value: Any) -> str:
        cleaned = sanitize_text(str(value) if value is not None else "", max_length=255)
        if not cleaned:
            raise ValueError("raw_description must not be empty.")
        return cleaned

    @field_validator("extracted_part_number", "quoted_origin", mode="before")
    @classmethod
    def _clean_opt_100(cls, value: Any) -> str | None:
        return sanitize_text(value, max_length=100)

    @field_validator("notes", mode="before")
    @classmethod
    def _clean_notes(cls, value: Any) -> str | None:
        return sanitize_text(value, max_length=500)

    @field_validator("unit_price", mode="before")
    @classmethod
    def _parse_unit_price(cls, value: Any) -> Decimal:
        if isinstance(value, bool) or value is None:
            raise ValueError("unit_price must be a positive decimal number.")
        try:
            dec = Decimal(str(value).strip())
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("unit_price must be a valid decimal number.") from exc
        if not dec.is_finite() or dec <= Decimal("0") or dec > Decimal("9999999999.99"):
            raise ValueError("unit_price must be between 0.01 and 9999999999.99.")
        return dec.quantize(DECIMAL_2, rounding=ROUND_HALF_UP)


class SupplierQuoteConfirmedData(BaseModel):
    """Human-confirmed structured data for a SUPPLIER_QUOTE document."""

    model_config = ConfigDict(extra="forbid")

    supplier_name: str = Field(min_length=1, max_length=200)
    erp_supplier_id: int | None = Field(default=None, gt=0)
    erp_supplier_code: str | None = Field(default=None, max_length=50)
    currency: Literal["USD"] = "USD"
    lead_time_days: int | None = Field(default=None, gt=0)
    lead_time_text: str | None = Field(default=None, max_length=100)
    valid_until: date | None = None
    items: list[SupplierQuoteItemConfirmed] = Field(min_length=1)

    @field_validator("supplier_name", mode="before")
    @classmethod
    def _clean_supplier_name(cls, value: Any) -> str:
        cleaned = sanitize_text(str(value) if value is not None else "", max_length=200)
        if not cleaned:
            raise ValueError("supplier_name must not be empty.")
        return cleaned

    @field_validator("erp_supplier_code", "lead_time_text", mode="before")
    @classmethod
    def _clean_opt_str(cls, value: Any) -> str | None:
        return sanitize_text(value, max_length=100)

    @field_validator("currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: Any) -> str:
        if value is None or str(value).strip() == "":
            return "USD"
        return str(value).strip().upper()

    @field_validator("valid_until", mode="before")
    @classmethod
    def _empty_date_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _validate_unique_line_numbers(self) -> SupplierQuoteConfirmedData:
        seen: set[int] = set()
        for item in self.items:
            if item.line_no in seen:
                raise ValueError(f"Duplicate line_no {item.line_no} in confirmed quote items.")
            seen.add(item.line_no)
        return self

    def to_storage_dict(self) -> dict[str, Any]:
        """Serialize confirmed supplier quote with fixed 2-decimal unit prices."""
        items_out: list[dict[str, Any]] = []
        for item in self.items:
            items_out.append(
                {
                    "line_no": item.line_no,
                    "case_item_id": item.case_item_id,
                    "raw_description": item.raw_description,
                    "extracted_part_number": item.extracted_part_number,
                    "quantity": item.quantity,
                    "unit_price": f"{item.unit_price:.2f}",
                    "quoted_origin": item.quoted_origin,
                    "lead_time_days": item.lead_time_days,
                    "notes": item.notes,
                }
            )
        return {
            "supplier_name": self.supplier_name,
            "erp_supplier_id": self.erp_supplier_id,
            "erp_supplier_code": self.erp_supplier_code,
            "currency": self.currency,
            "lead_time_days": self.lead_time_days,
            "lead_time_text": self.lead_time_text,
            "valid_until": self.valid_until.isoformat() if self.valid_until else None,
            "items": items_out,
        }


class DocumentReviewRequest(BaseModel):
    """Human review confirmation payload for PATCH /api/v1/documents/{id}/review."""

    model_config = ConfigDict(extra="forbid")

    confirmed_data: dict[str, Any]
    review_notes: str | None = Field(default=None, max_length=1000)
    erp_supplier_code: str | None = Field(default=None, max_length=50)


class DocumentReviewResponse(BaseModel):
    """Canonical response DTO for PATCH /api/v1/documents/{id}/review."""

    document_id: int
    review_status: str
    case_id: int | None = None
    case_no: str | None = None
    case_status: str | None = None
    reviewed_by: int
    reviewed_at: datetime
