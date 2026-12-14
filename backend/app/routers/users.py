"""User management router (MANAGER-only RBAC)."""

import math

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.security import hash_password, require_manager
from app.db import get_db
from app.models.enums import UserRole
from app.models.master import User
from app.schemas.users import (
    UserCreateRequest,
    UserListResponse,
    UserResponse,
    UserUpdateRequest,
)

router = APIRouter(
    tags=["users"],
    dependencies=[Depends(require_manager)],
)


@router.get("", response_model=UserListResponse)
def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> UserListResponse:
    """List system users with pagination (MANAGER only)."""
    total = int(db.execute(select(func.count()).select_from(User)).scalar_one())
    offset = (page - 1) * page_size
    users = list(
        db.execute(
            select(User).order_by(User.id.asc()).offset(offset).limit(page_size)
        )
        .scalars()
        .all()
    )
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return UserListResponse(
        items=[UserResponse.model_validate(u) for u in users],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreateRequest,
    db: Session = Depends(get_db),
) -> UserResponse:
    """Create a new user account (MANAGER only)."""
    normalized_email = payload.email.strip().lower()
    existing = db.execute(
        select(User).where(func.lower(User.email) == normalized_email)
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(
            f"User with email '{normalized_email}' already exists.",
            code="DUPLICATE_EMAIL",
            details={"email": normalized_email},
        )

    user = User(
        email=normalized_email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        role=payload.role,
        is_active=payload.is_active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)


@router.patch("/{user_id}", response_model=UserResponse)
def update_user(
    user_id: int,
    payload: UserUpdateRequest,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
) -> UserResponse:
    """Update user profile, role, active flag, or password (MANAGER only)."""
    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None:
        raise NotFoundError(
            f"User {user_id} was not found.",
            details={"user_id": user_id},
        )

    if user.id == current_user.id:
        if payload.role is not None and payload.role != UserRole.MANAGER:
            raise ValidationError(
                "A manager cannot demote their own role.",
                details={"user_id": user_id, "field": "role"},
            )
        if payload.is_active is False:
            raise ValidationError(
                "A manager cannot deactivate their own account.",
                details={"user_id": user_id, "field": "is_active"},
            )

    if payload.full_name is not None:
        user.full_name = payload.full_name.strip()
    if payload.role is not None:
        user.role = payload.role
    if payload.is_active is not None:
        user.is_active = payload.is_active
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)

    db.add(user)
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)
