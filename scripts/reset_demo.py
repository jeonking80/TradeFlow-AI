#!/usr/bin/env python3
"""Reset TradeFlow AI & Mock ERP databases to a clean, reproducible demo state.

Truncates all TradeFlow AI (25 tables) and Mock ERP (7 tables) tables with
`RESTART IDENTITY CASCADE`, resets all 6 custom document/PO sequences back to 1,
and re-runs both the TradeFlow backend seed and the Mock ERP seed.

Supported execution modes:
  1. Host Python (connects to localhost:5432 by default):
       backend/.venv/bin/python scripts/reset_demo.py
  2. Inside the backend container:
       docker compose exec backend python /app/scripts/reset_demo.py

Environment variables (optional):
  - TRADEFLOW_DB_URL (defaults to localhost:5432/tradeflow)
  - MOCK_ERP_DB_URL  (defaults to derived sibling mock_erp DB or localhost:5432/mock_erp)
  - POSTGRES_USER / POSTGRES_PASSWORD (used only when DB URL env vars are unset)
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

TRADEFLOW_TABLES: tuple[str, ...] = (
    "system_settings",
    "automation_jobs",
    "erp_sync_logs",
    "rag_query_audit_logs",
    "knowledge_chunks",
    "knowledge_documents",
    "email_drafts",
    "pending_clarifications",
    "agent_tool_calls",
    "agent_runs",
    "commercial_invoices",
    "purchase_order_items",
    "purchase_orders",
    "quotation_items",
    "quotations",
    "supplier_quote_items",
    "supplier_quotes",
    "supplier_rfqs",
    "documents",
    "rfq_case_items",
    "rfq_cases",
    "product_trade_meta",
    "products_cache",
    "customers",
    "users",
)

TRADEFLOW_SEQUENCES: tuple[str, ...] = (
    "seq_case_no",
    "seq_srfq_no",
    "seq_quo_no",
    "seq_po_no",
    "seq_inv_no",
)

MOCK_ERP_TABLES: tuple[str, ...] = (
    "erp_inventory_reservations",
    "erp_purchase_price_history",
    "erp_purchase_orders",
    "erp_inventory",
    "erp_product_suppliers",
    "erp_suppliers",
    "erp_products",
)

MOCK_ERP_SEQUENCES: tuple[str, ...] = ("seq_erp_po_no",)

# Canonical Mock ERP seed dataset used as a container fallback when mock-erp/app/seed.py
# is not mounted inside the backend container. Kept strictly identical to mock-erp/app/seed.py.
_FALLBACK_ERP_PRODUCTS: tuple[dict[str, object], ...] = (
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
)

_FALLBACK_ERP_SUPPLIERS: tuple[dict[str, object], ...] = (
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
)

_FALLBACK_ERP_PRODUCT_SUPPLIERS: tuple[dict[str, object], ...] = (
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
)


def normalize_db_url(url: str) -> str:
    """Ensure SQLAlchemy uses the psycopg v3 driver for PostgreSQL URLs."""
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def derive_sibling_db_url(base_url: str, target_db_name: str) -> str:
    """Replace only the database path component of a PostgreSQL URL."""
    parsed = urlsplit(base_url)
    return urlunsplit(
        (parsed.scheme, parsed.netloc, f"/{target_db_name}", parsed.query, parsed.fragment)
    )


def resolve_db_urls(
    tradeflow_override: str | None = None,
    mock_erp_override: str | None = None,
) -> tuple[str, str]:
    """Resolve TradeFlow and Mock ERP DB URLs from CLI args, env vars, or local defaults."""
    pg_user = os.environ.get("POSTGRES_USER", "tradeflow")
    pg_password = os.environ.get("POSTGRES_PASSWORD", "tradeflow_dev_pw")
    default_tradeflow = f"postgresql+psycopg://{pg_user}:{pg_password}@localhost:5432/tradeflow"

    tradeflow_url = normalize_db_url(
        tradeflow_override or os.environ.get("TRADEFLOW_DB_URL") or default_tradeflow
    )
    if mock_erp_override:
        mock_erp_url = normalize_db_url(mock_erp_override)
    elif os.environ.get("MOCK_ERP_DB_URL"):
        mock_erp_url = normalize_db_url(os.environ["MOCK_ERP_DB_URL"])
    else:
        mock_erp_url = derive_sibling_db_url(tradeflow_url, "mock_erp")

    return tradeflow_url, mock_erp_url


def reset_database(
    engine: Engine,
    tables: tuple[str, ...],
    sequences: tuple[str, ...],
    label: str,
) -> tuple[int, int]:
    """Truncate existing canonical tables and reset custom sequences to 1."""
    with engine.begin() as conn:
        existing_tables = {
            row[0]
            for row in conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        }
        tables_to_truncate = [t for t in tables if t in existing_tables]
        if tables_to_truncate:
            quoted_tables = ", ".join(f'"{t}"' for t in tables_to_truncate)
            conn.execute(text(f"TRUNCATE TABLE {quoted_tables} RESTART IDENTITY CASCADE"))

        existing_sequences = {
            row[0]
            for row in conn.execute(
                text("SELECT sequencename FROM pg_sequences WHERE schemaname = 'public'")
            )
        }
        sequences_reset = 0
        for seq in sequences:
            if seq in existing_sequences:
                conn.execute(text(f'ALTER SEQUENCE "{seq}" RESTART WITH 1'))
                sequences_reset += 1

    print(
        f"[reset_demo] {label}: truncated {len(tables_to_truncate)} table(s), "
        f"reset {sequences_reset} sequence(s)."
    )
    return len(tables_to_truncate), sequences_reset


def _run_module_seed(service_dir: Path, env_overrides: dict[str, str], label: str) -> None:
    """Invoke `python -m app.seed` in a subprocess to avoid `app` package name collisions."""
    env = os.environ.copy()
    env.update(env_overrides)
    print(f"[reset_demo] Running {label} seed from {service_dir}...")
    subprocess.run(
        [sys.executable, "-m", "app.seed"],
        cwd=str(service_dir),
        env=env,
        check=True,
    )


def _seed_mock_erp_fallback(engine: Engine) -> None:
    """Seed mock_erp directly via SQL when mock-erp/app/seed.py is not mounted locally."""
    print("[reset_demo] Running built-in Mock ERP fallback seed...")
    with engine.begin() as conn:
        product_ids: dict[str, int] = {}
        for prod in _FALLBACK_ERP_PRODUCTS:
            prod_id = conn.execute(
                text(
                    """
                    INSERT INTO erp_products (
                        part_number, product_name, category, specification,
                        manufacturer, unit, is_active
                    )
                    VALUES (
                        :part_number, :product_name, :category, :specification,
                        :manufacturer, :unit, TRUE
                    )
                    RETURNING id
                    """
                ),
                prod,
            ).scalar_one()
            product_ids[str(prod["part_number"])] = int(prod_id)

            conn.execute(
                text(
                    """
                    INSERT INTO erp_inventory (
                        product_id, warehouse_code, on_hand_qty, reserved_qty,
                        avg_purchase_price, currency
                    )
                    VALUES (
                        :product_id, 'BUSAN-MAIN', :on_hand_qty, :reserved_qty,
                        :avg_purchase_price, 'USD'
                    )
                    """
                ),
                {
                    "product_id": prod_id,
                    "on_hand_qty": prod["on_hand_qty"],
                    "reserved_qty": prod["reserved_qty"],
                    "avg_purchase_price": prod["avg_purchase_price"],
                },
            )

        supplier_ids: dict[str, int] = {}
        for sup in _FALLBACK_ERP_SUPPLIERS:
            sup_id = conn.execute(
                text(
                    """
                    INSERT INTO erp_suppliers (
                        supplier_code, supplier_name, country, contact_name,
                        contact_email, phone, default_lead_time_days, payment_terms, is_active
                    )
                    VALUES (
                        :supplier_code, :supplier_name, :country, :contact_name,
                        :contact_email, :phone, :default_lead_time_days, :payment_terms, TRUE
                    )
                    RETURNING id
                    """
                ),
                sup,
            ).scalar_one()
            supplier_ids[str(sup["supplier_code"])] = int(sup_id)

        for mapping in _FALLBACK_ERP_PRODUCT_SUPPLIERS:
            prod_id = product_ids[str(mapping["part_number"])]
            sup_id = supplier_ids[str(mapping["supplier_code"])]
            conn.execute(
                text(
                    """
                    INSERT INTO erp_product_suppliers (
                        product_id, supplier_id, supplier_part_number,
                        last_unit_price, currency, lead_time_days, is_preferred
                    )
                    VALUES (
                        :product_id, :supplier_id, :supplier_part_number,
                        :last_unit_price, 'USD', :lead_time_days, :is_preferred
                    )
                    """
                ),
                {
                    "product_id": prod_id,
                    "supplier_id": sup_id,
                    "supplier_part_number": mapping["supplier_part_number"],
                    "last_unit_price": mapping["last_unit_price"],
                    "lead_time_days": mapping["lead_time_days"],
                    "is_preferred": mapping["is_preferred"],
                },
            )
            if mapping["last_unit_price"] is not None:
                conn.execute(
                    text(
                        """
                        INSERT INTO erp_purchase_price_history (
                            product_id, supplier_id, unit_price, currency,
                            source_po_id, effective_date
                        )
                        VALUES (
                            :product_id, :supplier_id, :unit_price, 'USD',
                            NULL, :effective_date
                        )
                        """
                    ),
                    {
                        "product_id": prod_id,
                        "supplier_id": sup_id,
                        "unit_price": mapping["last_unit_price"],
                        "effective_date": date(2026, 11, 1),
                    },
                )

    print(
        f"[reset_demo] Mock ERP fallback seed complete: "
        f"{len(product_ids)} products, {len(supplier_ids)} suppliers, "
        f"{len(_FALLBACK_ERP_PRODUCT_SUPPLIERS)} mappings."
    )


def locate_service_dirs() -> tuple[Path | None, Path | None]:
    """Locate backend and mock-erp directories across host and container layouts."""
    script_root = Path(__file__).resolve().parent.parent

    backend_dir: Path | None = None
    if (script_root / "backend" / "app" / "seed.py").is_file():
        backend_dir = script_root / "backend"
    elif (script_root / "app" / "seed.py").is_file():
        backend_dir = script_root
    elif Path("/app/app/seed.py").is_file():
        backend_dir = Path("/app")

    mock_erp_dir: Path | None = None
    if (script_root / "mock-erp" / "app" / "seed.py").is_file():
        mock_erp_dir = script_root / "mock-erp"

    return backend_dir, mock_erp_dir


def _maybe_reindex_sample_knowledge(
    tradeflow_url: str,
    *,
    skip_knowledge_index: bool,
) -> None:
    """Re-index the 5 sample knowledge PDFs when GEMINI_API_KEY is set."""
    if skip_knowledge_index:
        print("[reset_demo] --skip-knowledge-index set; skipped RAG knowledge re-indexing.")
        return

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print(
            "[reset_demo] GEMINI_API_KEY is unset; skipped RAG knowledge re-indexing. "
            "Run 'python scripts/index_sample_knowledge.py' once GEMINI_API_KEY is configured."
        )
        return

    index_script = Path(__file__).resolve().parent / "index_sample_knowledge.py"
    if not index_script.is_file():
        print(
            f"[reset_demo] WARNING: Knowledge indexer script not found at {index_script}; "
            "skipping RAG re-indexing.",
            file=sys.stderr,
        )
        return

    env = os.environ.copy()
    env["TRADEFLOW_DB_URL"] = tradeflow_url
    print("[reset_demo] GEMINI_API_KEY detected; re-indexing 5 sample RAG knowledge PDFs...")
    try:
        subprocess.run(
            [sys.executable, str(index_script)],
            env=env,
            check=True,
        )
    except (subprocess.CalledProcessError, OSError) as exc:
        detail = f"exit={exc.returncode}" if isinstance(exc, subprocess.CalledProcessError) else type(exc).__name__
        print(
            f"[reset_demo] WARNING: Automatic RAG knowledge re-indexing failed ({detail}). "
            "Core TradeFlow and Mock ERP databases were reset cleanly; you can retry with "
            "'python scripts/index_sample_knowledge.py'.",
            file=sys.stderr,
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reset TradeFlow AI and Mock ERP databases to a clean demo state."
    )
    parser.add_argument(
        "--tradeflow-db-url",
        default=None,
        help="Override TRADEFLOW_DB_URL",
    )
    parser.add_argument(
        "--mock-erp-db-url",
        default=None,
        help="Override MOCK_ERP_DB_URL",
    )
    parser.add_argument(
        "--no-seed",
        action="store_true",
        help="Only truncate tables and reset sequences without re-seeding",
    )
    parser.add_argument(
        "--skip-knowledge-index",
        action="store_true",
        help="Skip automatic sample RAG knowledge PDF indexing even when GEMINI_API_KEY is set",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    tradeflow_url, mock_erp_url = resolve_db_urls(
        tradeflow_override=args.tradeflow_db_url,
        mock_erp_override=args.mock_erp_db_url,
    )

    tradeflow_engine = create_engine(tradeflow_url, pool_pre_ping=True)
    mock_erp_engine = create_engine(mock_erp_url, pool_pre_ping=True)

    try:
        reset_database(tradeflow_engine, TRADEFLOW_TABLES, TRADEFLOW_SEQUENCES, "tradeflow")
        reset_database(mock_erp_engine, MOCK_ERP_TABLES, MOCK_ERP_SEQUENCES, "mock_erp")

        if not args.no_seed:
            backend_dir, mock_erp_dir = locate_service_dirs()
            if backend_dir is None:
                raise RuntimeError("Could not locate backend/app/seed.py to re-seed TradeFlow DB.")

            _run_module_seed(
                backend_dir,
                {"TRADEFLOW_DB_URL": tradeflow_url},
                "TradeFlow backend",
            )

            if mock_erp_dir is not None:
                _run_module_seed(
                    mock_erp_dir,
                    {"MOCK_ERP_DB_URL": mock_erp_url},
                    "Mock ERP",
                )
            else:
                _seed_mock_erp_fallback(mock_erp_engine)

            _maybe_reindex_sample_knowledge(
                tradeflow_url,
                skip_knowledge_index=args.skip_knowledge_index,
            )
    finally:
        tradeflow_engine.dispose()
        mock_erp_engine.dispose()

    print("[reset_demo] Demo environment reset complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

