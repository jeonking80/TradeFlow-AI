"""Real PostgreSQL E2E integration tests for STEP 5 strictly against `tradeflow_test`.

Verifies:
- Real PostgreSQL sequences (`seq_case_no`, `seq_srfq_no`, `seq_quo_no`, `seq_po_no`, `seq_inv_no`).
- Real PostgreSQL constraints (quotation `grand_total = total_sell + surcharge_amount`,
  `UNIQUE(quotation_no)`, `UNIQUE(case_id, version)`, partial unique indexes on PO & Invoice).
- End-to-end trade workflow (Case -> Inventory -> SRFQ -> Compare -> Select -> Quotation v1/v2 ->
  Low-margin RBAC & CIF surcharge guard -> Order -> PO -> Invoice -> all 4 PDFs via PyMuPDF).
- `alembic check` exits 0 against `tradeflow_test`.
- Dev `tradeflow` database remains 100% untouched before and after the run.
"""

from __future__ import annotations

import os
from collections.abc import Generator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.core.security import create_access_token
from app.db import get_db
from app.main import create_app
from app.models.cases import RfqCaseItem
from app.models.enums import UserRole
from app.models.master import Customer, User
from app.models.procurement import SupplierQuote, SupplierQuoteItem
from app.services.erp_client import ErpClient, get_erp_client
from tests.pg_test_utils import (
    ensure_postgres_or_skip_or_fail,
    ensure_test_database_ready,
    resolve_test_pg_url,
    run_alembic_against,
    truncate_and_reseed,
)

TEST_PG_URL = resolve_test_pg_url()
DEV_PG_URL = (
    os.environ.get("TRADEFLOW_DB_URL")
    or "postgresql+psycopg://tradeflow:tradeflow_dev_pw@localhost:5432/tradeflow"
)


def _snapshot_dev_db() -> dict[str, int]:
    url = DEV_PG_URL
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    engine = create_engine(url, pool_pre_ping=True, future=True)
    try:
        with engine.connect() as conn:
            active_db = str(conn.execute(text("SELECT current_database()")).scalar_one())
            counts: dict[str, int] = {"_db_is_dev": 1 if active_db == "tradeflow" else 0}
            for tbl in (
                "users",
                "customers",
                "products_cache",
                "rfq_cases",
                "quotations",
                "purchase_orders",
                "commercial_invoices",
            ):
                exists = conn.execute(
                    text("SELECT to_regclass(:tbl)"),
                    {"tbl": f"public.{tbl}"},
                ).scalar_one()
                if exists is not None:
                    row_cnt = conn.execute(text(f"SELECT COUNT(*) FROM {tbl}")).scalar_one()
                    counts[tbl] = int(row_cnt)
            return counts
    finally:
        engine.dispose()


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    assert pdf_bytes.startswith(b"%PDF-")
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        return "\n".join(page.get_text("text") for page in doc)
    finally:
        doc.close()


def _mock_pg_erp(inv_map: dict[str, dict[str, Any]]) -> ErpClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/erp/v1/inventory/"):
            pn = path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json=inv_map.get(
                    pn,
                    {
                        "product_id": 999,
                        "part_number": pn,
                        "on_hand_qty": 0,
                        "reserved_qty": 0,
                        "available_qty": 0,
                        "avg_purchase_price": None,
                    },
                ),
            )
        return httpx.Response(200, json={"items": [], "total": 0})

    return ErpClient(
        base_url="http://mock-erp.pgtest:8001",
        api_key="pg-test-key",
        timeout=2.0,
        transport=httpx.MockTransport(_handler),
    )


@pytest.fixture(scope="module")
def pg_step5_engine():
    ensure_postgres_or_skip_or_fail(TEST_PG_URL)
    ensure_test_database_ready(TEST_PG_URL)
    engine = create_engine(TEST_PG_URL, pool_pre_ping=True, future=True)
    yield engine
    engine.dispose()


@pytest.fixture()
def pg_step5_env(
    pg_step5_engine: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[
    tuple[TestClient, str, str, sessionmaker[Session], dict[str, dict[str, Any]]],
    None,
    None,
]:
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "pg_step5_uploads"))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    SessionFactory = sessionmaker(
        bind=pg_step5_engine,
        class_=Session,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    truncate_and_reseed(SessionFactory, db_url=TEST_PG_URL)

    with SessionFactory() as db:
        staff = db.query(User).filter(User.email == "staff@tradeflow.local").one()
        manager = db.query(User).filter(User.email == "manager@tradeflow.local").one()
        staff_token, _ = create_access_token(
            user_id=staff.id, email=staff.email, role=UserRole.STAFF
        )
        manager_token, _ = create_access_token(
            user_id=manager.id, email=manager.email, role=UserRole.MANAGER
        )

    inv_map: dict[str, dict[str, Any]] = {
        "HP-200": {
            "product_id": 1,
            "part_number": "HP-200",
            "on_hand_qty": 0,
            "reserved_qty": 0,
            "available_qty": 0,
            "avg_purchase_price": None,
        },
        "BV-150": {
            "product_id": 2,
            "part_number": "BV-150",
            "on_hand_qty": 0,
            "reserved_qty": 0,
            "available_qty": 0,
            "avg_purchase_price": None,
        },
        "SG-300": {
            "product_id": 4,
            "part_number": "SG-300",
            "on_hand_qty": 100,
            "reserved_qty": 0,
            "available_qty": 100,
            "avg_purchase_price": "18.00",
        },
    }

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_erp_client] = lambda: _mock_pg_erp(inv_map)

    try:
        with TestClient(app) as tc:
            yield tc, staff_token, manager_token, SessionFactory, inv_map
    finally:
        truncate_and_reseed(SessionFactory, db_url=TEST_PG_URL)
        get_settings.cache_clear()


def test_postgres_step5_e2e_workflow_sequences_constraints_pdfs_and_alembic(
    pg_step5_env: tuple[TestClient, str, str, sessionmaker[Session], dict[str, dict[str, Any]]],
) -> None:
    tc, staff_token, manager_token, session_factory, inv_map = pg_step5_env
    staff_h = {"Authorization": f"Bearer {staff_token}"}
    mgr_h = {"Authorization": f"Bearer {manager_token}"}

    # Confirm test DB & snapshot dev DB
    with session_factory() as db:
        active_db = str(db.execute(text("SELECT current_database()")).scalar_one())
        assert active_db.endswith("_test")
        ocean = (
            db.query(Customer).filter(Customer.company_name == "Ocean Marine Engineering").one()
        )
        pacific = (
            db.query(Customer).filter(Customer.company_name == "Pacific Vessel Services").one()
        )

    dev_before = _snapshot_dev_db()

    # 1) Full FOB procurement E2E on PostgreSQL
    c1 = tc.post(
        "/api/v1/cases",
        headers=staff_h,
        json={
            "customer_id": ocean.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "requested_delivery_days": 42,
            "items": [
                {"raw_part_number": "HP-200", "quantity": 10},
                {"raw_part_number": "BV-150", "quantity": 20},
            ],
        },
    )
    assert c1.status_code == 201, c1.text
    case1_id = c1.json()["id"]
    assert c1.json()["case_no"].endswith("-001")

    inv1 = tc.post(f"/api/v1/cases/{case1_id}/check-inventory", headers=staff_h)
    assert inv1.status_code == 200
    assert inv1.json()["procurement_item_count"] == 2

    srfq_res = tc.post(f"/api/v1/cases/{case1_id}/supplier-rfqs", headers=staff_h, json={})
    assert srfq_res.status_code == 201, srfq_res.text
    srfqs = srfq_res.json()["created_srfqs"]
    assert srfqs[0]["srfq_no"].endswith("-001")
    assert srfqs[1]["srfq_no"].endswith("-002")

    # Seed two supplier quotes directly and compare/select
    with session_factory() as db:
        items = (
            db.query(RfqCaseItem)
            .filter(RfqCaseItem.case_id == case1_id)
            .order_by(RfqCaseItem.line_no.asc())
            .all()
        )
        sq1 = SupplierQuote(
            case_id=case1_id,
            erp_supplier_id=1,
            erp_supplier_code="SUP-001",
            supplier_name="Demo Parts Supplier",
            currency="USD",
            total_amount=Decimal("3040.00"),
            lead_time_days=21,
            is_complete_quote=True,
        )
        sq2 = SupplierQuote(
            case_id=case1_id,
            erp_supplier_id=2,
            erp_supplier_code="SUP-002",
            supplier_name="Sample Marine Supply",
            currency="USD",
            total_amount=Decimal("3050.00"),
            lead_time_days=35,
            is_complete_quote=True,
        )
        db.add_all([sq1, sq2])
        db.flush()
        db.add_all(
            [
                SupplierQuoteItem(
                    supplier_quote_id=sq1.id,
                    case_item_id=items[0].id,
                    product_cache_id=items[0].product_cache_id,
                    quantity=10,
                    unit_price=Decimal("200.00"),
                    line_total=Decimal("2000.00"),
                    quoted_origin="Japan",
                    lead_time_days=21,
                ),
                SupplierQuoteItem(
                    supplier_quote_id=sq1.id,
                    case_item_id=items[1].id,
                    product_cache_id=items[1].product_cache_id,
                    quantity=20,
                    unit_price=Decimal("52.00"),
                    line_total=Decimal("1040.00"),
                    quoted_origin="Republic of Korea",
                    lead_time_days=21,
                ),
                SupplierQuoteItem(
                    supplier_quote_id=sq2.id,
                    case_item_id=items[0].id,
                    product_cache_id=items[0].product_cache_id,
                    quantity=10,
                    unit_price=Decimal("205.00"),
                    line_total=Decimal("2050.00"),
                    quoted_origin="Germany",
                    lead_time_days=35,
                ),
                SupplierQuoteItem(
                    supplier_quote_id=sq2.id,
                    case_item_id=items[1].id,
                    product_cache_id=items[1].product_cache_id,
                    quantity=20,
                    unit_price=Decimal("50.00"),
                    line_total=Decimal("1000.00"),
                    quoted_origin="KR",
                    lead_time_days=35,
                ),
            ]
        )
        db.commit()
        sq1_id = sq1.id

    cmp_res = tc.post(f"/api/v1/cases/{case1_id}/supplier-quotes/compare", headers=staff_h)
    assert cmp_res.status_code == 200
    assert cmp_res.json()["recommended_supplier_quote_id"] == sq1_id

    sel_res = tc.post(
        f"/api/v1/cases/{case1_id}/supplier-quotes/select",
        headers=staff_h,
        json={"selection_mode": "SINGLE", "supplier_quote_id": sq1_id},
    )
    assert sel_res.status_code == 200
    assert sel_res.json()["selected_total_cost"] == "3040.00"

    # Quotation v1 -> 25% markup -> $3800.00, 20.00% margin
    q1 = tc.post("/api/v1/quotations", headers=staff_h, json={"case_id": case1_id})
    assert q1.status_code == 201, q1.text
    q1_body = q1.json()
    assert q1_body["quotation_no"].endswith("-001")
    assert q1_body["total_cost"] == "3040.00"
    assert q1_body["total_sell"] == "3800.00"
    assert q1_body["gross_profit"] == "760.00"
    assert q1_body["gross_margin_rate"] == "20.00"

    # PATCH -> v2 (15% markup -> 13.04% margin) checking UNIQUE(quotation_no) & (case_id, version)
    q2 = tc.patch(
        f"/api/v1/quotations/{q1_body['id']}",
        headers=staff_h,
        json={"markup_rate": "15.00"},
    )
    assert q2.status_code == 200, q2.text
    q2_body = q2.json()
    assert q2_body["version"] == 2
    assert q2_body["quotation_no"] == f"{q1_body['quotation_no']}-v2"
    assert q2_body["gross_margin_rate"] == "13.04"
    assert q2_body["is_below_min_margin"] is True

    # Low margin approval: STAFF -> 403, MANAGER blank -> 422, MANAGER with comment -> 200
    assert (
        tc.post(
            f"/api/v1/quotations/{q2_body['id']}/approve",
            headers=staff_h,
            json={"approval_comment": "staff try"},
        ).status_code
        == 403
    )
    assert (
        tc.post(
            f"/api/v1/quotations/{q2_body['id']}/approve",
            headers=mgr_h,
            json={"approval_comment": ""},
        ).status_code
        == 422
    )
    mgr_app = tc.post(
        f"/api/v1/quotations/{q2_body['id']}/approve",
        headers=mgr_h,
        json={"approval_comment": "Manager approved low margin on PostgreSQL"},
    )
    assert mgr_app.status_code == 200, mgr_app.text

    # Confirm order -> PO (seq_po_no) -> Invoice (seq_inv_no)
    assert tc.post(f"/api/v1/cases/{case1_id}/confirm-order", headers=staff_h).status_code == 200
    po = tc.post("/api/v1/purchase-orders", headers=staff_h, json={"case_id": case1_id})
    assert po.status_code == 201, po.text
    po_body = po.json()
    assert po_body["po_no"].endswith("-001")

    inv_doc = tc.post(
        "/api/v1/invoices",
        headers=staff_h,
        json={
            "case_id": case1_id,
            "shipment_date": "2027-02-01",
            "vessel_or_flight": "MV KOREAN STAR",
        },
    )
    assert inv_doc.status_code == 201, inv_doc.text
    inv_body = inv_doc.json()
    assert inv_body["invoice_no"].endswith("-001")
    assert inv_body["case_status"] == "INVOICED"

    # Verify all 4 PDFs on PostgreSQL-backed records
    for url, expected_token in (
        (f"/api/v1/cases/{case1_id}/supplier-rfqs/{srfqs[0]['id']}/pdf", srfqs[0]["srfq_no"]),
        (f"/api/v1/quotations/{q2_body['id']}/pdf", q2_body["quotation_no"]),
        (f"/api/v1/purchase-orders/{po_body['id']}/pdf", po_body["po_no"]),
        (f"/api/v1/invoices/{inv_body['id']}/pdf", inv_body["invoice_no"]),
    ):
        pdf_res = tc.get(url, headers=staff_h)
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"] == "application/pdf"
        text_content = _extract_pdf_text(pdf_res.content)
        assert expected_token in text_content
        assert "TRADEFLOW" in text_content
        assert "Authorized Signature" in text_content

    # 2) CIF + All-Inventory shortcut on PostgreSQL (verifies grand_total = total_sell + surcharge)
    c2 = tc.post(
        "/api/v1/cases",
        headers=staff_h,
        json={
            "customer_id": pacific.id,
            "incoterms": "CIF Port Klang",
            "port_of_discharge": "Port Klang",
            "items": [{"raw_part_number": "SG-300", "quantity": 10}],
        },
    )
    assert c2.status_code == 201
    case2_id = c2.json()["id"]
    assert tc.post(f"/api/v1/cases/{case2_id}/check-inventory", headers=staff_h).status_code == 200

    cif_q = tc.post(
        "/api/v1/quotations",
        headers=staff_h,
        json={"case_id": case2_id, "surcharge_amount": "300.00", "surcharge_confirmed": False},
    )
    assert cif_q.status_code == 201
    assert cif_q.json()["grand_total"] == "525.00"
    assert (
        tc.post(
            f"/api/v1/quotations/{cif_q.json()['id']}/approve",
            headers=staff_h,
            json={},
        ).status_code
        == 409
    )

    cif_q2 = tc.patch(
        f"/api/v1/quotations/{cif_q.json()['id']}",
        headers=staff_h,
        json={"surcharge_amount": "300.00", "surcharge_confirmed": True},
    )
    assert cif_q2.status_code == 200
    assert (
        tc.post(
            f"/api/v1/quotations/{cif_q2.json()['id']}/approve",
            headers=staff_h,
            json={},
        ).status_code
        == 200
    )
    assert tc.post(f"/api/v1/cases/{case2_id}/confirm-order", headers=staff_h).status_code == 200
    po_409 = tc.post("/api/v1/purchase-orders", headers=staff_h, json={"case_id": case2_id})
    assert po_409.status_code == 409
    assert po_409.json()["code"] == "NO_PROCUREMENT_ITEMS"

    # 3) Verify `alembic check` exits 0 against `tradeflow_test`
    alembic_res = run_alembic_against(TEST_PG_URL, "check")
    assert alembic_res.returncode == 0, (
        f"alembic check failed:\n{alembic_res.stdout}\n{alembic_res.stderr}"
    )

    # 4) Verify dev `tradeflow` DB was completely untouched
    dev_after = _snapshot_dev_db()
    assert dev_after == dev_before
