"""Idempotent CLI seed script for TradeFlow AI demo users, settings, customers, and products."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.security import hash_password
from app.db import SessionLocal
from app.models.enums import UserRole
from app.models.master import Customer, ProductCache, ProductTradeMeta, User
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
        0.70,
        "Minimum cosine similarity score required for RAG evidence citation "
        "(tuned on gemini-embedding-2 768d clause chunks)",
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
    (
        "llm_pii_masking_enabled",
        True,
        "Mask emails, phone numbers, and bank accounts before sending text "
        "to external LLM/embedding APIs",
    ),
]

DEMO_CUSTOMERS: tuple[dict[str, Any], ...] = (
    {
        "company_name": "Ocean Marine Engineering",
        "country": "Singapore",
        "contact_name": "David Tan",
        "contact_email": "procurement@oceanmarine.example",
        "phone": "+65-6000-1001",
        "default_incoterms": "FOB Busan",
        "default_payment_terms": "T/T 30 days",
        "status": "ACTIVE",
        "is_new_customer": False,
        "notes": "Key demo overseas buyer for standard FOB procurement flow.",
    },
    {
        "company_name": "Pacific Vessel Services",
        "country": "Malaysia",
        "contact_name": "Ahmad Razak",
        "contact_email": "purchasing@pacificvessel.example",
        "phone": "+60-3-0000-2002",
        "default_incoterms": "CIF Port Klang",
        "default_payment_terms": "T/T 30 days",
        "status": "ACTIVE",
        "is_new_customer": False,
        "notes": "Key demo overseas buyer for non-FOB (CIF) manual surcharge workflow.",
    },
)

DEMO_PRODUCTS: tuple[dict[str, Any], ...] = (
    {
        "erp_product_id": 1,
        "part_number": "HP-200",
        "product_name": "Hydraulic Pump HP-200",
        "category": "Hydraulic System",
        "specification": "High-pressure marine axial piston hydraulic pump, 200 bar rated",
        "manufacturer": "Kagawa Marine Machinery",
        "unit": "EA",
        "hs_code": "8413.60",
        "origin_country": "Japan",
        "suppliers_json": [
            {
                "erp_supplier_id": 1,
                "erp_supplier_code": "SUP-001",
                "supplier_name": "Demo Parts Supplier",
                "country": "Republic of Korea",
                "contact_email": "sales@demoparts.example",
                "lead_time_days": 21,
                "last_purchase_price": "200.00",
                "is_preferred": True,
            },
            {
                "erp_supplier_id": 2,
                "erp_supplier_code": "SUP-002",
                "supplier_name": "Sample Marine Supply",
                "country": "Republic of Korea",
                "contact_email": "quotes@samplemarine.example",
                "lead_time_days": 35,
                "last_purchase_price": "205.00",
                "is_preferred": False,
            },
        ],
    },
    {
        "erp_product_id": 2,
        "part_number": "BV-150",
        "product_name": "Ball Valve BV-150",
        "category": "Valves & Piping",
        "specification": "SUS316 marine flanged ball valve, DN150, PN16",
        "manufacturer": "Hanbit Valve Co.",
        "unit": "EA",
        "hs_code": "8481.80",
        "origin_country": "Republic of Korea",
        "suppliers_json": [
            {
                "erp_supplier_id": 1,
                "erp_supplier_code": "SUP-001",
                "supplier_name": "Demo Parts Supplier",
                "country": "Republic of Korea",
                "contact_email": "sales@demoparts.example",
                "lead_time_days": 21,
                "last_purchase_price": "52.00",
                "is_preferred": True,
            },
            {
                "erp_supplier_id": 2,
                "erp_supplier_code": "SUP-002",
                "supplier_name": "Sample Marine Supply",
                "country": "Republic of Korea",
                "contact_email": "quotes@samplemarine.example",
                "lead_time_days": 35,
                "last_purchase_price": "50.00",
                "is_preferred": False,
            },
        ],
    },
    {
        "erp_product_id": 3,
        "part_number": "HP-200A-KIT",
        "product_name": "Hydraulic Pump HP-200A Repair Kit",
        "category": "Repair Kits",
        "specification": "Overhaul seal & valve plate repair kit for HP-200A series",
        "manufacturer": "Kagawa Marine Machinery",
        "unit": "EA",
        "hs_code": "8413.91",
        "origin_country": "Japan",
        "suppliers_json": [
            {
                "erp_supplier_id": 2,
                "erp_supplier_code": "SUP-002",
                "supplier_name": "Sample Marine Supply",
                "country": "Republic of Korea",
                "contact_email": "quotes@samplemarine.example",
                "lead_time_days": 28,
                "last_purchase_price": "82.00",
                "is_preferred": True,
            },
        ],
    },
    {
        "erp_product_id": 4,
        "part_number": "SG-300",
        "product_name": "Shaft Seal Gasket SG-300",
        "category": "Seals & Gaskets",
        "specification": "Marine stern tube shaft mechanical seal gasket, 300mm",
        "manufacturer": "Busan Marine Seal",
        "unit": "EA",
        "hs_code": "8484.20",
        "origin_country": "Republic of Korea",
        "suppliers_json": [
            {
                "erp_supplier_id": 1,
                "erp_supplier_code": "SUP-001",
                "supplier_name": "Demo Parts Supplier",
                "country": "Republic of Korea",
                "contact_email": "sales@demoparts.example",
                "lead_time_days": 14,
                "last_purchase_price": "18.00",
                "is_preferred": True,
            },
        ],
    },
    {
        "erp_product_id": 5,
        "part_number": "MP-900",
        "product_name": "Marine Pressure Sensor MP-900",
        "category": "Sensors & Instruments",
        "specification": "4-20mA marine engine room pressure transmitter, IP67",
        "manufacturer": "Rhine Marine Instruments",
        "unit": "EA",
        "hs_code": "9026.20",
        "origin_country": "Germany",
        "suppliers_json": [],
    },
)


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
    """Idempotently seed demo users, canonical settings, customers, products, and trade meta."""
    if (
        get_settings().app_env == "production"
        and os.getenv("ALLOW_PROD_DEMO_SEED", "").strip().lower() != "true"
    ):
        raise RuntimeError(
            "Refusing to seed default demo accounts in production environment."
        )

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

    db.flush()
    manager_user = db.execute(
        select(User).where(func.lower(User.email) == "manager@tradeflow.local")
    ).scalar_one_or_none()
    now_utc = datetime.now(UTC)

    customers_created = 0
    for cust_spec in DEMO_CUSTOMERS:
        existing_customer = db.execute(
            select(Customer).where(
                func.lower(Customer.company_name) == str(cust_spec["company_name"]).lower()
            )
        ).scalar_one_or_none()
        if existing_customer is None:
            customer_data = dict(cust_spec)
            if customer_data.get("status") == "ACTIVE" and manager_user is not None:
                customer_data.setdefault("approved_by", manager_user.id)
                customer_data.setdefault("approved_at", now_utc)
            db.add(Customer(**customer_data))
            customers_created += 1

    products_created = 0
    trade_meta_created = 0
    for prod_spec in DEMO_PRODUCTS:
        product = db.execute(
            select(ProductCache).where(ProductCache.part_number == prod_spec["part_number"])
        ).scalar_one_or_none()
        seeded_suppliers = [dict(entry) for entry in prod_spec["suppliers_json"]]
        if product is None:
            product = ProductCache(
                erp_product_id=prod_spec["erp_product_id"],
                part_number=prod_spec["part_number"],
                product_name=prod_spec["product_name"],
                category=prod_spec["category"],
                specification=prod_spec["specification"],
                manufacturer=prod_spec["manufacturer"],
                unit=prod_spec["unit"],
                suppliers_json=seeded_suppliers,
                is_active=True,
            )
            db.add(product)
            db.flush()
            products_created += 1
        elif not product.suppliers_json and seeded_suppliers:
            product.suppliers_json = seeded_suppliers
            db.add(product)

        existing_meta = db.execute(
            select(ProductTradeMeta).where(ProductTradeMeta.product_cache_id == product.id)
        ).scalar_one_or_none()
        if existing_meta is None:
            db.add(
                ProductTradeMeta(
                    product_cache_id=product.id,
                    hs_code=prod_spec["hs_code"],
                    origin_country=prod_spec["origin_country"],
                )
            )
            trade_meta_created += 1

    db.commit()
    return {
        "users_created": users_created,
        "settings_created": settings_created,
        "customers_created": customers_created,
        "products_created": products_created,
        "trade_meta_created": trade_meta_created,
    }


def seed_all(db: Session) -> dict[str, int]:
    """Alias for `seed_database` enforcing production seed safety guard."""
    return seed_database(db)


def main() -> None:
    """CLI entrypoint for `python -m app.seed`."""
    with SessionLocal() as db:
        result = seed_database(db)
    print(
        f"[TradeFlow Seed] Completed: "
        f"{result['users_created']} user(s), "
        f"{result['settings_created']} system setting(s), "
        f"{result['customers_created']} customer(s), "
        f"{result['products_created']} product(s), "
        f"{result['trade_meta_created']} trade meta row(s) created."
    )


if __name__ == "__main__":
    main()
