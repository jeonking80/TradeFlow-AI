"""Real PostgreSQL integration tests for STEP 4 running strictly against `tradeflow_test`.

Verifies:
- Hard safety guard `assert_safe_test_db_url` refuses non-`*_test` DB URLs (e.g., dev `tradeflow`).
- Real PostgreSQL `seq_case_no` generation (`CASE-YYYY-001`, `CASE-YYYY-002`).
- Real PostgreSQL SHA-256 unique constraint (`409 DUPLICATE_DOCUMENT`).
- Full upload + review persistence for both `CUSTOMER_RFQ` (including CIF surcharge)
  and `SUPPLIER_QUOTE` (including `origin_mismatch_flag` against `product_trade_meta`).
- Development `tradeflow` database remains 100% untouched before and after the test run.
"""

from __future__ import annotations

import os
from collections.abc import Generator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.core.errors import ConflictError, ForbiddenError, InvalidStateTransitionError
from app.core.security import create_access_token
from app.core.state_machine import validate_case_transition
from app.db import get_db
from app.main import create_app
from app.models.agent import PendingClarification
from app.models.cases import RfqCase, RfqCaseItem
from app.models.enums import CaseStatus, UserRole
from app.models.master import ProductCache, User
from app.models.procurement import SupplierQuote, SupplierQuoteItem
from app.models.trade_docs import PurchaseOrder, Quotation
from app.services.erp_client import ErpClient, get_erp_client
from app.services.extraction_service import (
    CustomerRfqExtracted,
    CustomerRfqItemExtracted,
    DocumentExtractionService,
    SupplierQuoteExtracted,
    SupplierQuoteItemExtracted,
    get_extraction_service,
)
from tests.pg_test_utils import (
    assert_safe_test_db_url,
    ensure_postgres_or_skip_or_fail,
    ensure_test_database_ready,
    resolve_test_pg_url,
    truncate_and_reseed,
)


def _resolve_sample_data_dir() -> Path:
    candidates = (
        Path(__file__).resolve().parents[1] / "sample_data",
        Path(__file__).resolve().parents[2] / "sample_data",
        Path("/app/sample_data"),
    )
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(
        f"sample_data directory not found in any expected location: {candidates}"
    )


SAMPLE_DATA_DIR = _resolve_sample_data_dir()
SAMPLE_RFQS = SAMPLE_DATA_DIR / "rfqs"
SAMPLE_QUOTES = SAMPLE_DATA_DIR / "supplier_quotes"

TEST_PG_URL = resolve_test_pg_url()
DEV_PG_URL = (
    os.environ.get("TRADEFLOW_DB_URL")
    or "postgresql+psycopg://tradeflow:tradeflow_dev_pw@localhost:5432/tradeflow"
)


class _PgFakeExtractor:
    """Deterministic structured extractor for PostgreSQL integration tests (no API key needed)."""

    def extract_customer_rfq(
        self,
        raw_text: str,
        *,
        model_name: str | None = None,
    ) -> CustomerRfqExtracted:
        if "Nordic Shipyards" in raw_text:
            return CustomerRfqExtracted(
                customer_name="Nordic Shipyards AS",
                contact_email="procurement@nordicshipyards.example",
                incoterms="CIF Rotterdam",
                port_of_discharge="Rotterdam",
                requested_delivery_text="within 5 weeks after order",
                requested_delivery_days=35,
                items=[
                    CustomerRfqItemExtracted(
                        line_no=1,
                        raw_description="Hydraulic Pump HP200A",
                        extracted_part_number="HP200A",
                        quantity=5,
                        unit="EA",
                    )
                ],
            )
        return CustomerRfqExtracted(
            customer_name="Ocean Marine Engineering",
            contact_email="procurement@oceanmarine.example",
            incoterms="FOB Busan",
            port_of_discharge="Singapore",
            requested_delivery_text="within 6 weeks after order",
            requested_delivery_days=42,
            items=[
                CustomerRfqItemExtracted(
                    line_no=1,
                    raw_description="Hydraulic Pump HP-200",
                    extracted_part_number="HP-200",
                    quantity=10,
                    unit="EA",
                ),
                CustomerRfqItemExtracted(
                    line_no=2,
                    raw_description="Ball Valve BV-150",
                    extracted_part_number="BV-150",
                    quantity=20,
                    unit="EA",
                ),
            ],
        )

    def extract_supplier_quote(
        self,
        raw_text: str,
        *,
        model_name: str | None = None,
    ) -> SupplierQuoteExtracted:
        return SupplierQuoteExtracted(
            supplier_name="Demo Parts Supplier",
            erp_supplier_code="SUP-001",
            currency="USD",
            lead_time_days=21,
            valid_until="2027-01-31",
            items=[
                SupplierQuoteItemExtracted(
                    line_no=1,
                    raw_description="Hydraulic Pump HP-200",
                    extracted_part_number="HP-200",
                    quantity=10,
                    unit_price=Decimal("200.00"),
                    quoted_origin="Germany",
                    lead_time_days=21,
                ),
                SupplierQuoteItemExtracted(
                    line_no=2,
                    raw_description="Ball Valve BV-150",
                    extracted_part_number="BV-150",
                    quantity=20,
                    unit_price=Decimal("52.00"),
                    quoted_origin="Republic of Korea",
                    lead_time_days=21,
                ),
            ],
        )


def _snapshot_dev_db() -> dict[str, int]:
    """Read-only snapshot of key table counts on the dev `tradeflow` DB."""
    url = DEV_PG_URL
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    engine = create_engine(url, pool_pre_ping=True, future=True)
    try:
        with engine.connect() as conn:
            active_db = str(conn.execute(text("SELECT current_database()")).scalar_one())
            counts: dict[str, int] = {"_db_is_dev": 1 if active_db == "tradeflow" else 0}
            for tbl in ("users", "customers", "products_cache", "rfq_cases", "documents"):
                exists = conn.execute(
                    text("SELECT to_regclass(:tbl)"),
                    {"tbl": f"public.{tbl}"},
                ).scalar_one()
                if exists is not None:
                    row_count = conn.execute(text(f"SELECT COUNT(*) FROM {tbl}")).scalar_one()
                    counts[tbl] = int(row_count)
            return counts
    finally:
        engine.dispose()


def test_assert_safe_test_db_url_blocks_dev_database() -> None:
    """Hard safety guard MUST refuse any non-`*_test` database URL."""
    with pytest.raises(RuntimeError, match="_test"):
        assert_safe_test_db_url(
            "postgresql+psycopg://tradeflow:pw@localhost:5432/tradeflow"
        )
    with pytest.raises(RuntimeError, match="_test"):
        assert_safe_test_db_url("postgresql://tradeflow:pw@localhost:5432/production")
    with pytest.raises(RuntimeError):
        assert_safe_test_db_url("sqlite:///:memory:")

    safe = assert_safe_test_db_url(
        "postgresql+psycopg://tradeflow:pw@localhost:5432/tradeflow_test"
    )
    assert safe.endswith("/tradeflow_test")


def test_require_pg_tests_fails_instead_of_skipping_when_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When PostgreSQL is unreachable, REQUIRE_PG_TESTS=1 must fail instead of skipping."""
    monkeypatch.setattr("tests.pg_test_utils.check_postgres_reachable", lambda _url: False)
    unreachable_test_url = "postgresql+psycopg://tradeflow:pw@127.0.0.1:59999/tradeflow_test"

    monkeypatch.setenv("REQUIRE_PG_TESTS", "1")
    with pytest.raises(pytest.fail.Exception, match="REQUIRE_PG_TESTS=1"):
        ensure_postgres_or_skip_or_fail(unreachable_test_url)

    monkeypatch.delenv("REQUIRE_PG_TESTS", raising=False)
    with pytest.raises(pytest.skip.Exception):
        ensure_postgres_or_skip_or_fail(unreachable_test_url)


@pytest.fixture(scope="module")
def pg_step4_engine():
    ensure_postgres_or_skip_or_fail(TEST_PG_URL)
    ensure_test_database_ready(TEST_PG_URL)

    engine = create_engine(TEST_PG_URL, pool_pre_ping=True, future=True)
    yield engine
    engine.dispose()


@pytest.fixture()
def pg_step4_client(
    pg_step4_engine: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, str, sessionmaker[Session]], None, None]:
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "pg_uploads"))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    SessionFactory = sessionmaker(
        bind=pg_step4_engine,
        class_=Session,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    truncate_and_reseed(SessionFactory, db_url=TEST_PG_URL)

    with SessionFactory() as db:
        # Verify seed_database already populated suppliers_json (SUP-001/002 on HP-200; MP-900=[])
        hp200 = db.query(ProductCache).filter(ProductCache.part_number == "HP-200").one()
        mp900 = db.query(ProductCache).filter(ProductCache.part_number == "MP-900").one()
        assert {s["erp_supplier_code"] for s in hp200.suppliers_json} == {"SUP-001", "SUP-002"}
        assert mp900.suppliers_json == []

        staff = db.query(User).filter(User.email == "staff@tradeflow.local").one()
        staff_token, _ = create_access_token(
            user_id=staff.id,
            email=staff.email,
            role=UserRole.STAFF,
        )

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    def _offline_erp() -> ErpClient:
        def _fail(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Mock ERP offline in PG test", request=request)

        return ErpClient(
            base_url="http://mock-erp.offline:8001",
            api_key="pg-test-key",
            timeout=1.0,
            transport=httpx.MockTransport(_fail),
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_extraction_service] = lambda: DocumentExtractionService(
        _PgFakeExtractor()
    )
    app.dependency_overrides[get_erp_client] = _offline_erp

    try:
        with TestClient(app) as tc:
            yield tc, staff_token, SessionFactory
    finally:
        truncate_and_reseed(SessionFactory, db_url=TEST_PG_URL)
        get_settings.cache_clear()


def test_postgres_documents_upload_seq_case_no_dedup_review_and_dev_db_untouched(
    pg_step4_client: tuple[TestClient, str, sessionmaker[Session]],
) -> None:
    tc, staff_token, session_factory = pg_step4_client
    headers = {"Authorization": f"Bearer {staff_token}"}

    # Verify active test session is strictly connected to `tradeflow_test`
    with session_factory() as db:
        active_db = str(db.execute(text("SELECT current_database()")).scalar_one())
        assert active_db.endswith("_test")

    dev_before = _snapshot_dev_db()

    # 1) Upload RFQ-2026-001.pdf -> seq_case_no generates CASE-YYYY-001
    rfq1_bytes = (SAMPLE_RFQS / "RFQ-2026-001.pdf").read_bytes()
    r1 = tc.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("RFQ-2026-001.pdf", rfq1_bytes, "application/pdf")},
        data={"document_type": "CUSTOMER_RFQ", "auto_create_case": "true"},
    )
    assert r1.status_code == 201, r1.text
    b1 = r1.json()
    assert b1["case_no"].endswith("-001")
    assert b1["extraction_method"] == "PYMUPDF"
    assert b1["ocr_confidence"] == "100.00"
    case1_id = b1["case_id"]
    doc1_id = b1["document_id"]

    # 2) Duplicate SHA-256 rejected by PostgreSQL unique constraint check -> 409
    dup = tc.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("RFQ-2026-001-dup.pdf", rfq1_bytes, "application/pdf")},
        data={"document_type": "CUSTOMER_RFQ"},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "DUPLICATE_DOCUMENT"
    assert dup.json()["details"]["existing_document_id"] == doc1_id

    # 3) Second distinct RFQ -> seq_case_no generates CASE-YYYY-002 with CIF surcharge flag
    rfq3_bytes = (SAMPLE_RFQS / "RFQ-2026-003-mismatch.pdf").read_bytes()
    r2 = tc.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("RFQ-2026-003-mismatch.pdf", rfq3_bytes, "application/pdf")},
        data={"document_type": "CUSTOMER_RFQ", "auto_create_case": "true"},
    )
    assert r2.status_code == 201, r2.text
    b2 = r2.json()
    assert b2["case_no"].endswith("-002")
    assert b2["extracted_data"]["requires_manual_surcharge"] is True
    assert b2["unmatched_part_numbers"] == ["HP200A"]

    with session_factory() as db:
        case2 = db.query(RfqCase).filter(RfqCase.id == b2["case_id"]).one()
        assert case2.requires_manual_surcharge is True

    # 4) Upload SUPPLIER_QUOTE linked to case1
    sq_bytes = (SAMPLE_QUOTES / "SQ-SUP001-DemoParts.pdf").read_bytes()
    sq_up = tc.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("SQ-SUP001-DemoParts.pdf", sq_bytes, "application/pdf")},
        data={
            "document_type": "SUPPLIER_QUOTE",
            "case_id": str(case1_id),
            "erp_supplier_code": "SUP-001",
        },
    )
    assert sq_up.status_code == 201, sq_up.text
    sq_doc_id = sq_up.json()["document_id"]

    # 4a) Unregistered supplier SUP-999 -> 422 SUPPLIER_NOT_FOUND
    bad_sup = tc.patch(
        f"/api/v1/documents/{sq_doc_id}/review",
        headers=headers,
        json={
            "erp_supplier_code": "SUP-999",
            "confirmed_data": {
                "supplier_name": "Unregistered Vendor",
                "erp_supplier_code": "SUP-999",
                "currency": "USD",
                "items": [
                    {
                        "line_no": 1,
                        "extracted_part_number": "HP-200",
                        "raw_description": "Hydraulic Pump HP-200",
                        "quantity": 10,
                        "unit_price": "200.00",
                    }
                ],
            },
        },
    )
    assert bad_sup.status_code == 422
    assert bad_sup.json()["code"] == "SUPPLIER_NOT_FOUND"

    # 4b) Mismatched part number ZZ-999 -> 422 PART_NUMBER_MISMATCH (no line_no fallback)
    bad_part = tc.patch(
        f"/api/v1/documents/{sq_doc_id}/review",
        headers=headers,
        json={
            "erp_supplier_code": "SUP-001",
            "confirmed_data": {
                "supplier_name": "Demo Parts Supplier",
                "erp_supplier_code": "SUP-001",
                "currency": "USD",
                "items": [
                    {
                        "line_no": 1,
                        "extracted_part_number": "ZZ-999",
                        "raw_description": "Unknown Part ZZ-999",
                        "quantity": 10,
                        "unit_price": "200.00",
                    }
                ],
            },
        },
    )
    assert bad_part.status_code == 422
    assert bad_part.json()["code"] == "PART_NUMBER_MISMATCH"

    # 4c) Valid SUP-001 confirmation with origin mismatch persists cleanly
    sq_rev = tc.patch(
        f"/api/v1/documents/{sq_doc_id}/review",
        headers=headers,
        json={
            "erp_supplier_code": "SUP-001",
            "confirmed_data": {
                "supplier_name": "Demo Parts Supplier",
                "erp_supplier_code": "SUP-001",
                "currency": "USD",
                "lead_time_days": 21,
                "valid_until": "2027-01-31",
                "items": [
                    {
                        "line_no": 1,
                        "extracted_part_number": "HP-200",
                        "raw_description": "Hydraulic Pump HP-200",
                        "quantity": 10,
                        "unit_price": "200.00",
                        "quoted_origin": "Germany",
                    },
                    {
                        "line_no": 2,
                        "extracted_part_number": "BV-150",
                        "raw_description": "Ball Valve BV-150",
                        "quantity": 20,
                        "unit_price": "52.00",
                        "quoted_origin": "Republic of Korea",
                    },
                ],
            },
        },
    )
    assert sq_rev.status_code == 200, sq_rev.text
    assert sq_rev.json()["review_status"] == "CONFIRMED"

    with session_factory() as db:
        sq = db.query(SupplierQuote).filter(SupplierQuote.document_id == sq_doc_id).one()
        assert sq.erp_supplier_id == 1
        assert sq.erp_supplier_code == "SUP-001"
        assert sq.total_amount == Decimal("3040.00")
        assert sq.has_origin_mismatch is True
        items = (
            db.query(SupplierQuoteItem)
            .filter(SupplierQuoteItem.supplier_quote_id == sq.id)
            .all()
        )
        by_origin = {item.quoted_origin: item for item in items}
        assert by_origin["Germany"].origin_mismatch_flag is True
        assert by_origin["Republic of Korea"].origin_mismatch_flag is False

    # 5) Verify DB-backed validate_case_transition against real PostgreSQL tables
    with session_factory() as db:
        staff = db.query(User).filter(User.email == "staff@tradeflow.local").one()
        pg_case = RfqCase(
            case_no="CASE-2026-PG99",
            status=CaseStatus.RECEIVED,
            incoterms="CIF Rotterdam",
            requires_manual_surcharge=True,
            surcharge_confirmed=False,
        )
        db.add(pg_case)
        db.flush()
        db.add(
            RfqCaseItem(
                case_id=pg_case.id,
                line_no=1,
                raw_product_name="Shaft Seal Gasket SG-300",
                raw_part_number="SG-300",
                quantity=5,
                fulfillment_source="INVENTORY",
            )
        )
        clar = PendingClarification(
            case_id=pg_case.id,
            clarification_type="OCR_UNCERTAIN",
            question_text="Confirm quantity",
            status="PENDING",
        )
        db.add(clar)
        db.commit()

        # Open clarification -> 409
        with pytest.raises(InvalidStateTransitionError):
            validate_case_transition(
                db, pg_case, CaseStatus.QUOTATION_PENDING_APPROVAL, is_agent=False
            )

        clar.status = "RESOLVED"
        db.add(clar)
        db.commit()
        assert (
            validate_case_transition(
                db, pg_case, CaseStatus.QUOTATION_PENDING_APPROVAL, is_agent=False
            )
            == CaseStatus.QUOTATION_PENDING_APPROVAL
        )

        # Low-margin + unconfirmed CIF quotation
        pg_case.status = CaseStatus.QUOTATION_PENDING_APPROVAL
        quo = Quotation(
            quotation_no="QUO-2026-PG99",
            case_id=pg_case.id,
            version=1,
            status="PENDING_APPROVAL",
            currency="USD",
            incoterms="CIF Rotterdam",
            port_of_loading="Busan, Republic of Korea",
            valid_until=date(2027, 1, 31),
            applied_markup_rate=Decimal("10.00"),
            total_cost=Decimal("500.00"),
            total_sell=Decimal("550.00"),
            surcharge_amount=Decimal("0.00"),
            grand_total=Decimal("550.00"),
            gross_profit=Decimal("50.00"),
            gross_margin_rate=Decimal("9.09"),
            min_gross_margin_threshold=Decimal("15.00"),
            is_below_min_margin=True,
            requires_manual_surcharge=True,
            surcharge_confirmed=False,
        )
        db.add_all([pg_case, quo])
        db.commit()

        with pytest.raises(ConflictError) as pg_cif:
            validate_case_transition(
                db, pg_case, CaseStatus.APPROVED, actor_role=UserRole.MANAGER, is_agent=False
            )
        assert pg_cif.value.code == "SURCHARGE_NOT_CONFIRMED"

        pg_case.surcharge_confirmed = True
        quo.surcharge_confirmed = True
        db.add_all([pg_case, quo])
        db.commit()

        with pytest.raises(ForbiddenError) as pg_low_margin:
            validate_case_transition(
                db, pg_case, CaseStatus.APPROVED, actor_role=UserRole.STAFF, is_agent=False
            )
        assert pg_low_margin.value.code == "MANAGER_APPROVAL_REQUIRED"

        assert (
            validate_case_transition(
                db, pg_case, CaseStatus.APPROVED, actor_role=UserRole.MANAGER, is_agent=False
            )
            == CaseStatus.APPROVED
        )

        # ORDERED + ERP_SYNCED PO -> STAFF 403, MANAGER OK
        pg_case.status = CaseStatus.ORDERED
        po = PurchaseOrder(
            po_no="PO-2026-PG99",
            case_id=pg_case.id,
            quotation_id=quo.id,
            erp_supplier_id=1,
            erp_supplier_code="SUP-001",
            supplier_name="Demo Parts Supplier",
            currency="USD",
            total_amount=Decimal("500.00"),
            status="ERP_SYNCED",
            created_by=staff.id,
        )
        db.add_all([pg_case, po])
        db.commit()

        with pytest.raises(ForbiddenError) as pg_po_err:
            validate_case_transition(
                db, pg_case, CaseStatus.CANCELLED, actor_role=UserRole.STAFF, is_agent=False
            )
        assert pg_po_err.value.code == "MANAGER_APPROVAL_REQUIRED"

        assert (
            validate_case_transition(
                db, pg_case, CaseStatus.CANCELLED, actor_role=UserRole.MANAGER, is_agent=False
            )
            == CaseStatus.CANCELLED
        )

    # 6) Verify development `tradeflow` DB was completely untouched
    dev_after = _snapshot_dev_db()
    assert dev_after == dev_before
