"""System settings request and response schemas (13 canonical keys)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

TWO_DECIMAL_PLACES = Decimal("0.01")


def format_decimal_2(value: Any) -> str:
    """Parse numeric or string value via Decimal and format with exactly 2 decimal places."""
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid decimal number.")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError) as exc:
        raise ValueError("Invalid decimal value.") from exc
    if not dec.is_finite():
        raise ValueError("Decimal value must be finite.")
    return str(dec.quantize(TWO_DECIMAL_PLACES, rounding=ROUND_HALF_UP))


def _parse_decimal(value: Any) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid decimal number.")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError) as exc:
        raise ValueError("Invalid decimal value.") from exc
    if not dec.is_finite():
        raise ValueError("Decimal value must be finite.")
    return dec.quantize(TWO_DECIMAL_PLACES, rounding=ROUND_HALF_UP)


class SystemSettingsResponse(BaseModel):
    """Canonical 13 trade policy and AI operational settings."""

    default_markup_rate: str
    min_gross_margin_rate: str
    quotation_validity_days: int
    inspection_shipping_buffer_days: int
    supplier_quote_due_days: int
    ocr_confidence_threshold: str
    rag_similarity_threshold: str
    rag_top_k: int
    agent_max_steps: int
    new_customer_default_payment_terms: str
    supplier_comparison_policy: str
    gemini_model: str
    llm_pii_masking_enabled: bool


class SystemSettingsUpdateRequest(BaseModel):
    """Partial update payload for the 13 canonical system settings (MANAGER-only)."""

    model_config = ConfigDict(extra="forbid")

    default_markup_rate: Decimal | None = None
    min_gross_margin_rate: Decimal | None = None
    quotation_validity_days: int | None = Field(default=None, ge=1, le=365)
    inspection_shipping_buffer_days: int | None = Field(default=None, ge=0, le=90)
    supplier_quote_due_days: int | None = Field(default=None, ge=1, le=90)
    ocr_confidence_threshold: Decimal | None = None
    rag_similarity_threshold: Decimal | None = None
    rag_top_k: int | None = Field(default=None, ge=1, le=20)
    agent_max_steps: int | None = Field(default=None, ge=1, le=50)
    new_customer_default_payment_terms: str | None = Field(
        default=None,
        min_length=1,
        max_length=150,
    )
    supplier_comparison_policy: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
    )
    gemini_model: str | None = Field(default=None, min_length=1, max_length=100)
    llm_pii_masking_enabled: bool | None = None

    @field_validator("llm_pii_masking_enabled", mode="before")
    @classmethod
    def require_strict_bool(cls, value: Any) -> Any:
        if value is not None and not isinstance(value, bool):
            raise ValueError("llm_pii_masking_enabled must be a boolean.")
        return value

    @field_validator(
        "quotation_validity_days",
        "inspection_shipping_buffer_days",
        "supplier_quote_due_days",
        "rag_top_k",
        "agent_max_steps",
        mode="before",
    )
    @classmethod
    def reject_bool_for_int(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Boolean is not a valid integer setting value.")
        return value

    @field_validator("default_markup_rate", mode="before")
    @classmethod
    def validate_markup_rate(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        dec = _parse_decimal(value)
        if dec < Decimal("0.00") or dec > Decimal("999.99"):
            raise ValueError("default_markup_rate must be between 0.00 and 999.99.")
        return dec

    @field_validator("min_gross_margin_rate", mode="before")
    @classmethod
    def validate_min_gross_margin(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        dec = _parse_decimal(value)
        if dec < Decimal("0.00") or dec > Decimal("100.00"):
            raise ValueError("min_gross_margin_rate must be between 0.00 and 100.00.")
        return dec

    @field_validator("ocr_confidence_threshold", mode="before")
    @classmethod
    def validate_ocr_threshold(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        dec = _parse_decimal(value)
        if dec < Decimal("0.00") or dec > Decimal("100.00"):
            raise ValueError("ocr_confidence_threshold must be between 0.00 and 100.00.")
        return dec

    @field_validator("rag_similarity_threshold", mode="before")
    @classmethod
    def validate_rag_similarity(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        dec = _parse_decimal(value)
        if dec < Decimal("0.00") or dec > Decimal("1.00"):
            raise ValueError("rag_similarity_threshold must be between 0.00 and 1.00.")
        return dec

    @field_validator(
        "new_customer_default_payment_terms",
        "supplier_comparison_policy",
        "gemini_model",
    )
    @classmethod
    def strip_non_empty_str(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Setting string value cannot be blank.")
        return stripped
