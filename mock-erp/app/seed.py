"""Idempotent CLI seed script for mock_erp database (docs/02_database_design.md Section 7.3).

All seeded records are virtual portfolio demo data (zero real enterprise/customer info).
Run via: python -m app.seed
"""

import logging
import os
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal, init_db
from app.models import (
    ErpInventory,
    ErpProduct,
    ErpProductSupplier,
    ErpPurchasePriceHistory,
    ErpSupplier,
)

logger = logging.getLogger(__name__)

SEED_PRODUCTS: list[dict[str, object]] = [
    {
        "part_number": "HP-200",
        "product_name": "Hydraulic Pump HP-200",
        "category": "Hydraulic System",
        "specification": "High-pressure marine axial piston hydraulic pump, 200 bar rated",
        "manufacturer": "Kagawa Marine Machinery",
        "unit": "EA",
        "on_hand_qty": 0,
        "reserved_qty": 0,
        "avg_purchase_price": None,
    },
    {
        "part_number": "BV-150",
        "product_name": "Ball Valve BV-150",
        "category": "Valves & Piping",
        "specification": "SUS316 marine flanged ball valve, DN150, PN16",
        "manufacturer": "Hanbit Valve Co.",
        "unit": "EA",
        "on_hand_qty": 0,
        "reserved_qty": 0,
        "avg_purchase_price": None,
    },
    {
        "part_number": "HP-200A-KIT",
        "product_name": "Hydraulic Pump HP-200A Repair Kit",
        "category": "Repair Kits",
        "specification": "Overhaul seal & valve plate repair kit for HP-200A series",
        "manufacturer": "Kagawa Marine Machinery",
        "unit": "EA",
        "on_hand_qty": 50,
        "reserved_qty": 0,
        "avg_purchase_price": Decimal("80.00"),
    },
    {
        "part_number": "SG-300",
        "product_name": "Shaft Seal Gasket SG-300",
        "category": "Seals & Gaskets",
        "specification": "Marine stern tube shaft mechanical seal gasket, 300mm",
        "manufacturer": "Busan Marine Seal",
        "unit": "EA",
        "on_hand_qty": 100,
        "reserved_qty": 0,
        "avg_purchase_price": Decimal("18.00"),
    },
    {
        # Intentionally has NO registered supplier or purchase price history
        # to support the UNREGISTERED_PRICE_OR_SUPPLIER Agent branching scenario.
        "part_number": "MP-900",
        "product_name": "Marine Pressure Sensor MP-900",
        "category": "Sensors & Instruments",
        "specification": "4-20mA marine engine room pressure transmitter, IP67",
        "manufacturer": "Rhine Marine Instruments",
        "unit": "EA",
        "on_hand_qty": 0,
        "reserved_qty": 0,
        "avg_purchase_price": None,
    },
]

SEED_SUPPLIERS: list[dict[str, object]] = [
    {
        "supplier_code": "SUP-001",
        "supplier_name": "Demo Parts Supplier",
        "country": "Republic of Korea",
        "contact_name": "Lee Jiwon",
        "contact_email": "sales@demoparts.example",
        "phone": "+82-51-000-0101",
        "default_lead_time_days": 21,
        "payment_terms": "T/T 30 days",
    },
    {
        "supplier_code": "SUP-002",
        "supplier_name": "Sample Marine Supply",
        "country": "Republic of Korea",
        "contact_name": "Choi Hyunjun",
        "contact_email": "quotes@samplemarine.example",
        "phone": "+82-51-000-0202",
        "default_lead_time_days": 35,
        "payment_terms": "T/T 30 days",
    },
]

# MP-900 is intentionally excluded from product-supplier mappings and price history.
SEED_PRODUCT_SUPPLIERS: list[dict[str, object]] = [
    {
        "part_number": "HP-200",
        "supplier_code": "SUP-001",
        "supplier_part_number": "DPS-HP200",
        "last_unit_price": Decimal("200.00"),
        "lead_time_days": 21,
        "is_preferred": True,
    },
    {
        "part_number": "BV-150",
        "supplier_code": "SUP-001",
        "supplier_part_number": "DPS-BV150",
        "last_unit_price": Decimal("52.00"),
        "lead_time_days": 21,
        "is_preferred": True,
    },
    {
        "part_number": "SG-300",
        "supplier_code": "SUP-001",
        "supplier_part_number": "DPS-SG300",
        "last_unit_price": Decimal("18.00"),
        "lead_time_days": 14,
        "is_preferred": True,
    },
    {
        "part_number": "HP-200",
        "supplier_code": "SUP-002",
        "supplier_part_number": "SMS-HP200",
        "last_unit_price": Decimal("205.00"),
        "lead_time_days": 35,
        "is_preferred": False,
    },
    {
        "part_number": "BV-150",
        "supplier_code": "SUP-002",
        "supplier_part_number": "SMS-BV150",
        "last_unit_price": Decimal("50.00"),
        "lead_time_days": 35,
        "is_preferred": False,
    },
    {
        "part_number": "HP-200A-KIT",
        "supplier_code": "SUP-002",
        "supplier_part_number": "SMS-HP200A-KIT",
        "last_unit_price": Decimal("82.00"),
        "lead_time_days": 28,
        "is_preferred": True,
    },
]


def seed_mock_erp(db: Session) -> dict[str, int]:
    """Idempotently seed products, inventory, suppliers, mappings, and baseline price history."""
    if (
        get_settings().app_env == "production"
        and os.getenv("ALLOW_PROD_DEMO_SEED", "").strip().lower() != "true"
    ):
        raise RuntimeError(
            "Refusing to seed default demo data in production environment."
        )

    products_by_part: dict[str, ErpProduct] = {}
    suppliers_by_code: dict[str, ErpSupplier] = {}

    for p_data in SEED_PRODUCTS:
        part_number = str(p_data["part_number"])
        product = db.scalar(select(ErpProduct).where(ErpProduct.part_number == part_number))
        if product is None:
            product = ErpProduct(
                part_number=part_number,
                product_name=str(p_data["product_name"]),
                category=str(p_data["category"]),
                specification=str(p_data["specification"]),
                manufacturer=str(p_data["manufacturer"]),
                unit=str(p_data["unit"]),
                is_active=True,
            )
            db.add(product)
            db.flush()
        products_by_part[part_number] = product

        inventory = db.scalar(
            select(ErpInventory).where(ErpInventory.product_id == product.id)
        )
        if inventory is None:
            inventory = ErpInventory(
                product_id=product.id,
                warehouse_code="BUSAN-MAIN",
                on_hand_qty=int(p_data["on_hand_qty"]),
                reserved_qty=int(p_data["reserved_qty"]),
                avg_purchase_price=p_data["avg_purchase_price"],  # type: ignore[arg-type]
                currency="USD",
            )
            db.add(inventory)

    for s_data in SEED_SUPPLIERS:
        supplier_code = str(s_data["supplier_code"])
        supplier = db.scalar(
            select(ErpSupplier).where(ErpSupplier.supplier_code == supplier_code)
        )
        if supplier is None:
            supplier = ErpSupplier(
                supplier_code=supplier_code,
                supplier_name=str(s_data["supplier_name"]),
                country=str(s_data["country"]),
                contact_name=str(s_data["contact_name"]),
                contact_email=str(s_data["contact_email"]),
                phone=str(s_data["phone"]),
                default_lead_time_days=int(s_data["default_lead_time_days"]),
                payment_terms=str(s_data["payment_terms"]),
                is_active=True,
            )
            db.add(supplier)
            db.flush()
        suppliers_by_code[supplier_code] = supplier

    mapping_count = 0
    for m_data in SEED_PRODUCT_SUPPLIERS:
        product = products_by_part[str(m_data["part_number"])]
        supplier = suppliers_by_code[str(m_data["supplier_code"])]
        mapping = db.scalar(
            select(ErpProductSupplier).where(
                ErpProductSupplier.product_id == product.id,
                ErpProductSupplier.supplier_id == supplier.id,
            )
        )
        if mapping is None:
            mapping = ErpProductSupplier(
                product_id=product.id,
                supplier_id=supplier.id,
                supplier_part_number=str(m_data["supplier_part_number"]),
                last_unit_price=m_data["last_unit_price"],  # type: ignore[arg-type]
                currency="USD",
                lead_time_days=int(m_data["lead_time_days"]),
                is_preferred=bool(m_data["is_preferred"]),
            )
            db.add(mapping)
        mapping_count += 1

        existing_history = db.scalar(
            select(ErpPurchasePriceHistory).where(
                ErpPurchasePriceHistory.product_id == product.id,
                ErpPurchasePriceHistory.supplier_id == supplier.id,
            )
        )
        if existing_history is None and m_data["last_unit_price"] is not None:
            db.add(
                ErpPurchasePriceHistory(
                    product_id=product.id,
                    supplier_id=supplier.id,
                    unit_price=m_data["last_unit_price"],  # type: ignore[arg-type]
                    currency="USD",
                    source_po_id=None,
                    effective_date=date(2026, 11, 1),
                )
            )

    db.commit()
    return {
        "products": len(products_by_part),
        "suppliers": len(suppliers_by_code),
        "product_suppliers": mapping_count,
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    init_db()
    with SessionLocal() as db:
        summary = seed_mock_erp(db)
    logger.info("Mock ERP seed complete: %s", summary)


if __name__ == "__main__":
    main()
