"""Authentication request and response schemas."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import UserRole

BCRYPT_MAX_PASSWORD_BYTES = 72

EmailAddress = Annotated[
    str,
    Field(
        min_length=3,
        max_length=255,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    ),
]


def validate_bcrypt_password_length(value: str) -> str:
    """Ensure password does not exceed bcrypt's 72-byte UTF-8 limit."""
    if len(value.encode("utf-8")) > BCRYPT_MAX_PASSWORD_BYTES:
        raise ValueError("Password must not exceed 72 UTF-8 bytes.")
    return value


class UserPublic(BaseModel):
    """Public user profile embedded in auth responses."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailAddress
    full_name: str
    role: UserRole
    is_active: bool


class LoginRequest(BaseModel):
    """Email and password login request payload."""

    email: EmailAddress
    password: str = Field(min_length=1, max_length=128)

    @field_validator("password")
    @classmethod
    def check_password_bytes(cls, value: str) -> str:
        return validate_bcrypt_password_length(value)


class LoginResponse(BaseModel):
    """JWT bearer login response payload."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserPublic


class LogoutResponse(BaseModel):
    """Logout acknowledgement response."""

    status: str = "ok"
