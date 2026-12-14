"""Password hashing (bcrypt), JWT token management (PyJWT), and RBAC FastAPI dependencies."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.db import get_db
from app.models.enums import UserRole
from app.models.master import User

bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    hashed = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(
    *,
    user_id: int,
    email: str,
    role: UserRole,
    expires_minutes: int | None = None,
) -> tuple[str, int]:
    """Create a signed JWT access token and return (token, expires_in_seconds)."""
    settings = get_settings()
    ttl_minutes = expires_minutes if expires_minutes is not None else settings.jwt_expire_minutes
    expires_delta = timedelta(minutes=ttl_minutes)
    now = datetime.now(UTC)
    expire = now + expires_delta

    payload: dict[str, Any] = {
        "sub": str(user_id),
        "email": email,
        "role": role.value if isinstance(role, UserRole) else str(role),
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, int(expires_delta.total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT access token."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError(
            "Access token has expired.",
            code="TOKEN_EXPIRED",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError(
            "Invalid authentication token.",
            code="UNAUTHORIZED",
        ) from exc

    if not isinstance(payload, dict) or "sub" not in payload:
        raise UnauthorizedError(
            "Malformed authentication token.",
            code="UNAUTHORIZED",
        )
    return payload


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Resolve and validate the authenticated active User from the Bearer JWT."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise UnauthorizedError(
            "Authentication credentials were not provided.",
            code="UNAUTHORIZED",
        )

    payload = decode_access_token(credentials.credentials)
    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError) as exc:
        raise UnauthorizedError("Invalid token subject.", code="UNAUTHORIZED") from exc

    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None:
        raise UnauthorizedError("User account not found.", code="UNAUTHORIZED")
    if not user.is_active:
        raise UnauthorizedError("User account is inactive.", code="UNAUTHORIZED")
    return user


def require_role(*roles: UserRole) -> Callable[..., User]:
    """Return a dependency enforcing that the current user holds one of the allowed roles."""
    allowed = frozenset(roles)
    manager_only = allowed == frozenset({UserRole.MANAGER})

    def _checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed:
            code = "MANAGER_APPROVAL_REQUIRED" if manager_only else "FORBIDDEN"
            message = (
                "MANAGER role is required to perform this action."
                if manager_only
                else "You do not have permission to perform this action."
            )
            raise ForbiddenError(
                message,
                code=code,
                details={
                    "current_role": current_user.role.value,
                    "required_roles": sorted(r.value for r in allowed),
                },
            )
        return current_user

    return _checker


require_manager = require_role(UserRole.MANAGER)
