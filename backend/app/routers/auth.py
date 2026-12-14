"""Authentication router: login, logout, and current user profile."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import UnauthorizedError
from app.core.security import create_access_token, get_current_user, verify_password
from app.db import get_db
from app.models.master import User
from app.schemas.auth import LoginRequest, LoginResponse, LogoutResponse, UserPublic

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    """Authenticate a user by email and password and issue a JWT access token."""
    normalized_email = payload.email.strip().lower()
    user = db.execute(
        select(User).where(func.lower(User.email) == normalized_email)
    ).scalar_one_or_none()

    if user is None or not verify_password(payload.password, user.password_hash):
        raise UnauthorizedError("Invalid email or password.", code="UNAUTHORIZED")

    if not user.is_active:
        raise UnauthorizedError("User account is inactive.", code="UNAUTHORIZED")

    user.last_login_at = datetime.now(UTC)
    db.add(user)
    db.commit()
    db.refresh(user)

    token, expires_in = create_access_token(
        user_id=user.id,
        email=user.email,
        role=user.role,
    )
    return LoginResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=UserPublic.model_validate(user),
    )


@router.get("/me", response_model=UserPublic)
def get_me(current_user: User = Depends(get_current_user)) -> UserPublic:
    """Return the authenticated user's profile and role."""
    return UserPublic.model_validate(current_user)


@router.post("/logout", response_model=LogoutResponse)
def logout(_current_user: User = Depends(get_current_user)) -> LogoutResponse:
    """Acknowledge client-side JWT logout."""
    return LogoutResponse(status="ok")
