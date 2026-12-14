"""User management request and response schemas (MANAGER-only endpoints)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import UserRole
from app.schemas.auth import EmailAddress, validate_bcrypt_password_length


class UserResponse(BaseModel):
    """User record returned by user management endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailAddress
    full_name: str
    role: UserRole
    is_active: bool
    last_login_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class UserCreateRequest(BaseModel):
    """Create a new TradeFlow user account."""

    email: EmailAddress
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=100)
    role: UserRole = UserRole.STAFF
    is_active: bool = True

    @field_validator("password")
    @classmethod
    def check_password_bytes(cls, value: str) -> str:
        return validate_bcrypt_password_length(value)


class UserUpdateRequest(BaseModel):
    """Partially update a user's profile, role, active state, or password."""

    full_name: str | None = Field(default=None, min_length=1, max_length=100)
    role: UserRole | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def check_password_bytes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_bcrypt_password_length(value)


class UserListResponse(BaseModel):
    """Paginated list response for user management."""

    items: list[UserResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
