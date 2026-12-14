"""Idempotent CLI seed script for TradeFlow AI demo users and canonical system settings."""

from __future__ import annotations

import os
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db import SessionLocal
from app.models.enums import UserRole
from app.models.master import User
from app.models.operations import SystemSetting

CANONICAL_SYSTEM_SETTINGS: list[tuple[str, Any, str]] = [
    (
        "default_markup_rate",
        25.00,
        "Default markup rate over purchase unit cost (%, NUMERIC(5,2))",
    ),
    (
        "min_gross_margin_rate",
        15.00,
        "Minimum gross margin rate over sell price (%; below requires MANAGER approval)",
    ),
    (
        "quotation_validity_days",
        30,
        "Default quotation validity period in days",
    ),
    (
        "inspection_shipping_buffer_days",
        7,
        "Inspection and shipping preparation buffer added to supplier lead time (days)",
    ),
    (
        "supplier_quote_due_days",
        5,
        "Default supplier quotation response due window (business days)",
    ),
    (
        "ocr_confidence_threshold",
        70.00,
        "Minimum OCR confidence percentage before flagging document as uncertain",
    ),
    (
        "rag_similarity_threshold",
        0.65,
        "Minimum cosine similarity score required for RAG evidence citation",
    ),
    (
        "rag_top_k",
        5,
        "Maximum number of knowledge chunks retrieved per RAG query",
    ),
    (
        "agent_max_steps",
        12,
        "Maximum tool execution steps per single AI Agent run",
    ),
    (
        "new_customer_default_payment_terms",
        "30% Advance, 70% Prior to Shipment",
        "Default payment terms applied to newly drafted overseas customers",
    ),
    (
        "supplier_comparison_policy",
        "TOTAL_COST_ASC_THEN_LEAD_TIME_ASC",
        "Deterministic supplier quote comparison ranking policy",
    ),
    (
        "gemini_model",
        "gemini-3.5-flash-lite",
        "Default Gemini LLM model identifier",
    ),
]


def _default_demo_users() -> list[dict[str, Any]]:
    staff_pw = os.environ.get("DEMO_STAFF_PASSWORD", "Staff1234!")
    manager_pw = os.environ.get("DEMO_MANAGER_PASSWORD", "Manager1234!")
    return [
        {
            "email": "staff@tradeflow.local",
            "password": staff_pw,
            "full_name": "Kim Minsoo",
            "role": UserRole.STAFF,
        },
        {
            "email": "manager@tradeflow.local",
            "password": manager_pw,
            "full_name": "Park Jihoon",
            "role": UserRole.MANAGER,
        },
    ]


def seed_database(db: Session) -> dict[str, int]:
    """Idempotently seed demo users and all 12 canonical system_settings entries."""
    users_created = 0
    for spec in _default_demo_users():
        normalized_email = spec["email"].lower()
        existing_user = db.execute(
            select(User).where(func.lower(User.email) == normalized_email)
        ).scalar_one_or_none()
        if existing_user is None:
            db.add(
                User(
                    email=normalized_email,
                    password_hash=hash_password(spec["password"]),
                    full_name=spec["full_name"],
                    role=spec["role"],
                    is_active=True,
                )
            )
            users_created += 1

    settings_created = 0
    for key, value_json, description in CANONICAL_SYSTEM_SETTINGS:
        existing_setting = db.execute(
            select(SystemSetting).where(SystemSetting.key == key)
        ).scalar_one_or_none()
        if existing_setting is None:
            db.add(
                SystemSetting(
                    key=key,
                    value_json=value_json,
                    description=description,
                )
            )
            settings_created += 1

    db.commit()
    return {
        "users_created": users_created,
        "settings_created": settings_created,
    }


def main() -> None:
    """CLI entrypoint for `python -m app.seed`."""
    with SessionLocal() as db:
        result = seed_database(db)
    print(
        f"[TradeFlow Seed] Completed: "
        f"{result['users_created']} user(s) created, "
        f"{result['settings_created']} system setting(s) created."
    )


if __name__ == "__main__":
    main()
