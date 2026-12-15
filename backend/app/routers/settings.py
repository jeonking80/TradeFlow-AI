"""Centralized system settings router (Any Auth GET, MANAGER-only PATCH)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import get_current_user, require_manager
from app.db import get_db
from app.models.master import User
from app.models.operations import SystemSetting
from app.schemas.settings import (
    SystemSettingsResponse,
    SystemSettingsUpdateRequest,
    format_decimal_2,
)
from app.seed import CANONICAL_SYSTEM_SETTINGS

router = APIRouter(prefix="/settings", tags=["settings"])

DECIMAL_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "default_markup_rate",
        "min_gross_margin_rate",
        "ocr_confidence_threshold",
        "rag_similarity_threshold",
    }
)
INT_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "quotation_validity_days",
        "inspection_shipping_buffer_days",
        "supplier_quote_due_days",
        "rag_top_k",
        "agent_max_steps",
    }
)
BOOL_SETTING_KEYS: frozenset[str] = frozenset({"llm_pii_masking_enabled"})
CANONICAL_DEFAULTS: dict[str, tuple[Any, str]] = {
    key: (default_val, desc) for key, default_val, desc in CANONICAL_SYSTEM_SETTINGS
}


def _build_settings_response(db: Session) -> SystemSettingsResponse:
    rows = list(
        db.execute(
            select(SystemSetting).where(SystemSetting.key.in_(CANONICAL_DEFAULTS.keys()))
        ).scalars()
    )
    db_map: dict[str, Any] = {row.key: row.value_json for row in rows}

    resolved: dict[str, Any] = {}
    for key, (default_val, _desc) in CANONICAL_DEFAULTS.items():
        raw_val = db_map.get(key, default_val)
        if key in DECIMAL_SETTING_KEYS:
            resolved[key] = format_decimal_2(raw_val)
        elif key in INT_SETTING_KEYS:
            resolved[key] = int(raw_val)
        elif key in BOOL_SETTING_KEYS:
            if isinstance(raw_val, bool):
                resolved[key] = raw_val
            elif isinstance(raw_val, str):
                resolved[key] = raw_val.strip().lower() in ("true", "1", "yes", "on")
            else:
                resolved[key] = bool(raw_val)
        else:
            resolved[key] = str(raw_val)

    if get_settings().app_env == "production":
        resolved["llm_pii_masking_enabled"] = True

    return SystemSettingsResponse(**resolved)


def _is_falsy_setting_value(value: Any) -> bool:
    """Return True if a setting payload value attempts to disable a boolean flag."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, str):
        return value.strip().lower() in ("false", "0", "no", "off", "")
    return not bool(value)


@router.get("", response_model=SystemSettingsResponse)
def get_system_settings(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SystemSettingsResponse:
    """Return the canonical 13 trade policy and AI operational settings."""
    return _build_settings_response(db)


@router.patch("", response_model=SystemSettingsResponse)
def update_system_settings(
    payload: SystemSettingsUpdateRequest,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
) -> SystemSettingsResponse:
    """Partially update canonical system settings (MANAGER only)."""
    if (
        get_settings().app_env == "production"
        and "llm_pii_masking_enabled" in payload.model_fields_set
        and payload.llm_pii_masking_enabled is not None
        and _is_falsy_setting_value(payload.llm_pii_masking_enabled)
    ):
        raise AppError(
            "PII masking cannot be disabled in production environment.",
            code="PRODUCTION_PII_MASKING_REQUIRED",
            status_code=422,
            details={"setting": "llm_pii_masking_enabled", "app_env": "production"},
        )

    now = datetime.now(UTC)
    updated_any = False

    for key in payload.model_fields_set:
        value = getattr(payload, key)
        if value is None:
            continue

        stored_value: Any
        if isinstance(value, Decimal):
            stored_value = format_decimal_2(value)
        else:
            stored_value = value

        setting_row = db.execute(
            select(SystemSetting).where(SystemSetting.key == key)
        ).scalar_one_or_none()
        if setting_row is None:
            _, description = CANONICAL_DEFAULTS[key]
            setting_row = SystemSetting(
                key=key,
                value_json=stored_value,
                description=description,
                updated_by=current_user.id,
                updated_at=now,
            )
        else:
            setting_row.value_json = stored_value
            setting_row.updated_by = current_user.id
            setting_row.updated_at = now

        db.add(setting_row)
        updated_any = True

    if updated_any:
        db.commit()

    return _build_settings_response(db)
