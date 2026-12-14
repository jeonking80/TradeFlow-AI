"""Customer master request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

CustomerStatus = Literal["DRAFT", "ACTIVE", "INACTIVE"]
CustomerCreateStatus = Literal["DRAFT", "ACTIVE"]


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


class CustomerResponse(BaseModel):
    """Customer record returned by customer endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    company_name: str
    country: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    phone: str | None = None
    default_incoterms: str
    default_payment_terms: str
    status: CustomerStatus
    is_new_customer: bool
    approved_by: int | None = None
    approved_at: datetime | None = None
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class CustomerDetailResponse(CustomerResponse):
    """Customer detail response including linked RFQ case summary count."""

    rfq_case_count: int = 0


class CustomerListResponse(BaseModel):
    """Paginated list response for customers."""

    items: list[CustomerResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class CustomerCreateRequest(BaseModel):
    """Create a new overseas customer (defaults to ACTIVE, or DRAFT if requested)."""

    company_name: str = Field(min_length=1, max_length=200)
    country: str | None = Field(default=None, max_length=100)
    contact_name: str | None = Field(default=None, max_length=100)
    contact_email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=50)
    default_incoterms: str = Field(default="FOB Busan", min_length=1, max_length=50)
    default_payment_terms: str = Field(default="T/T 30 days", min_length=1, max_length=150)
    status: CustomerCreateStatus | None = None
    is_new_customer: bool | None = None
    notes: str | None = Field(default=None, max_length=4000)

    @field_validator("company_name", "default_incoterms", "default_payment_terms")
    @classmethod
    def strip_required_str(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be blank.")
        return stripped

    @field_validator("country", "contact_name", "contact_email", "phone", "notes")
    @classmethod
    def strip_optional_str(cls, value: str | None) -> str | None:
        return _clean_optional_str(value)


class CustomerUpdateRequest(BaseModel):
    """Partially update customer profile and trading terms."""

    company_name: str | None = Field(default=None, min_length=1, max_length=200)
    country: str | None = Field(default=None, max_length=100)
    contact_name: str | None = Field(default=None, max_length=100)
    contact_email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=50)
    default_incoterms: str | None = Field(default=None, min_length=1, max_length=50)
    default_payment_terms: str | None = Field(default=None, min_length=1, max_length=150)
    status: CustomerStatus | None = None
    notes: str | None = Field(default=None, max_length=4000)

    @field_validator("company_name", "default_incoterms", "default_payment_terms")
    @classmethod
    def strip_non_empty_if_set(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be blank.")
        return stripped

    @field_validator("country", "contact_name", "contact_email", "phone", "notes")
    @classmethod
    def strip_optional_str(cls, value: str | None) -> str | None:
        return _clean_optional_str(value)


class CustomerApproveRequest(BaseModel):
    """Optional approval parameters when MANAGER activates a DRAFT customer."""

    default_payment_terms: str | None = Field(default=None, min_length=1, max_length=150)
    notes: str | None = Field(default=None, max_length=4000)

    @field_validator("default_payment_terms")
    @classmethod
    def strip_terms(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("default_payment_terms cannot be blank.")
        return stripped


class CustomerApproveResponse(BaseModel):
    """Response returned when a MANAGER approves a DRAFT customer."""

    id: int
    customer_id: int
    company_name: str
    country: str | None = None
    contact_email: str | None = None
    status: CustomerStatus
    default_payment_terms: str
    notes: str | None = None
    approved_by: int
    approved_role: str
    approved_at: datetime
