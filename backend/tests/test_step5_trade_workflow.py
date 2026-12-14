"""Unit and FastAPI integration tests for STEP 5 trade workflow and document automation."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.models.agent import PendingClarification
from app.models.cases import RfqCase, RfqCaseItem
from app.models.enums import CaseStatus
from app.models.master import Customer
from app.models.procurement import SupplierQuote, SupplierQuoteItem
from app.models.trade_docs import PurchaseOrder
from app.services.erp_client import ErpClient, get_erp_client


def _make_mock_erp_client(inventory_map: dict[str, dict[str, Any]]) -> ErpClient:
    """Return an ErpClient backed by httpx.MockTransport serving custom inventory per SKU."""

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/erp/v1/inventory/"):
            part_no = path.rsplit("/", 1)[-1]
            data = inventory_map.get(
                part_no,
                {
                    "product_id": 999,
                    "part_number": part_no,
                    "on_hand_qty": 0,
                    "reserved_qty": 0,
                    "available_qty": 0,
                    "avg_purchase_price": None,
                },
            )
            return httpx.Response(200, json=data)
        if path == "/erp/v1/suppliers":
            return httpx.Response(200, json={"items": [], "total": 0})
        return httpx.Response(404, json={"detail": "Not found"})

    return ErpClient(
        base_url="http://mock-erp.test:8001",
        api_key="test-key",
        timeout=2.0,
        transport=httpx.MockTransport(_handler),
    )


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    assert pdf_bytes.startswith(b"%PDF-")
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        return "\n".join(page.get_text("text") for page in doc)
    finally:
        doc.close()


@pytest.fixture()
def step5_client(
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, dict[str, dict[str, Any]]], None, None]:
    """Provide a TestClient wired to SQLite DB + mutable Mock ERP inventory map."""
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "step5_uploads"))
    get_settings.cache_clear()

    inventory_map: dict[str, dict[str, Any]] = {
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
        "HP-200A-KIT": {
            "product_id": 3,
            "part_number": "HP-200A-KIT",
            "on_hand_qty": 50,
            "reserved_qty": 0,
            "available_qty": 50,
            "avg_purchase_price": "80.00",
        },
    }

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_erp_client] = lambda: _make_mock_erp_client(inventory_map)

    try:
        with TestClient(app) as tc:
            yield tc, inventory_map
    finally:
        get_settings.cache_clear()


def _seed_two_supplier_quotes(
    db: Session,
    *,
    case_id: int,
    hp_item: RfqCaseItem,
    bv_item: RfqCaseItem,
) -> tuple[SupplierQuote, SupplierQuote]:
    """Attach SUP-001 ($3040, 21d) and SUP-002 ($3050, 35d, HP-200 origin Germany mismatch)."""
    sq1 = SupplierQuote(
        case_id=case_id,
        erp_supplier_id=1,
        erp_supplier_code="SUP-001",
        supplier_name="Demo Parts Supplier",
        currency="USD",
        total_amount=Decimal("3040.00"),
        lead_time_days=21,
        lead_time_text="3 weeks",
        is_complete_quote=True,
    )
    sq2 = SupplierQuote(
        case_id=case_id,
        erp_supplier_id=2,
        erp_supplier_code="SUP-002",
        supplier_name="Sample Marine Supply",
        currency="USD",
        total_amount=Decimal("3050.00"),
        lead_time_days=35,
        lead_time_text="5 weeks",
        is_complete_quote=True,
    )
    db.add_all([sq1, sq2])
    db.flush()

    db.add_all(
        [
            SupplierQuoteItem(
                supplier_quote_id=sq1.id,
                case_item_id=hp_item.id,
                product_cache_id=hp_item.product_cache_id,
                quantity=hp_item.quantity,
                unit_price=Decimal("200.00"),
                line_total=Decimal("2000.00"),
                quoted_origin="Japan",
                lead_time_days=21,
            ),
            SupplierQuoteItem(
                supplier_quote_id=sq1.id,
                case_item_id=bv_item.id,
                product_cache_id=bv_item.product_cache_id,
                quantity=bv_item.quantity,
                unit_price=Decimal("52.00"),
                line_total=Decimal("1040.00"),
                quoted_origin="Republic of Korea",
                lead_time_days=21,
            ),
            SupplierQuoteItem(
                supplier_quote_id=sq2.id,
                case_item_id=hp_item.id,
                product_cache_id=hp_item.product_cache_id,
                quantity=hp_item.quantity,
                unit_price=Decimal("205.00"),
                line_total=Decimal("2050.00"),
                quoted_origin="Germany",
                lead_time_days=35,
            ),
            SupplierQuoteItem(
                supplier_quote_id=sq2.id,
                case_item_id=bv_item.id,
                product_cache_id=bv_item.product_cache_id,
                quantity=bv_item.quantity,
                unit_price=Decimal("50.00"),
                line_total=Decimal("1000.00"),
                quoted_origin="South Korea",
                lead_time_days=35,
            ),
        ]
    )
    db.commit()
    return sq1, sq2


def test_full_procurement_flow_pricing_and_4_pdfs(
    step5_client: tuple[TestClient, dict[str, dict[str, Any]]],
    db_session: Session,
    staff_token: str,
) -> None:
    """Verify full FOB workflow: Case -> Inventory -> SRFQ -> Compare -> QUO -> PO -> INV + PDFs."""
    tc, _inv = step5_client
    headers = {"Authorization": f"Bearer {staff_token}"}

    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    # 1) Create Case (HP-200 x 10, BV-150 x 20)
    create_res = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "requested_delivery_days": 42,
            "items": [
                {"raw_part_number": "HP-200", "quantity": 10},
                {"raw_part_number": "BV-150", "quantity": 20},
            ],
        },
    )
    assert create_res.status_code == 201, create_res.text
    case_data = create_res.json()
    case_id = case_data["id"]
    assert case_data["status"] == "RECEIVED"
    assert case_data["requires_manual_surcharge"] is False
    assert len(case_data["items"]) == 2

    # Verify list cases endpoint & canonical fields
    list_res = tc.get("/api/v1/cases", headers=headers)
    assert list_res.status_code == 200
    list_body = list_res.json()
    assert list_body["total"] == 1
    assert list_body["items"][0]["case_no"] == case_data["case_no"]
    assert list_body["items"][0]["item_count"] == 2
    assert list_body["items"][0]["surcharge_amount"] == "0.00"

    # 2) Inventory Check -> both PROCUREMENT
    inv_res = tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=headers)
    assert inv_res.status_code == 200, inv_res.text
    inv_body = inv_res.json()
    assert inv_body["all_items_in_stock"] is False
    assert inv_body["inventory_item_count"] == 0
    assert inv_body["procurement_item_count"] == 2
    for row in inv_body["items"]:
        assert row["fulfillment_source"] == "PROCUREMENT"
        assert row["confirmed_unit_cost"] is None

    # 3) Create SRFQs (auto-discover SUP-001 & SUP-002 from products_cache.suppliers_json)
    srfq_res = tc.post(
        f"/api/v1/cases/{case_id}/supplier-rfqs",
        headers=headers,
        json={"notes": "Please include origin certificate."},
    )
    assert srfq_res.status_code == 201, srfq_res.text
    srfq_body = srfq_res.json()
    assert srfq_body["case_status"] == "WAITING_SUPPLIER_QUOTES"
    assert len(srfq_body["created_srfqs"]) == 2
    assert len(srfq_body["email_draft_ids"]) == 2
    srfq1 = srfq_body["created_srfqs"][0]
    srfq2 = srfq_body["created_srfqs"][1]

    # Mark srfq1 SENT_CONFIRMED
    sent_res = tc.patch(
        f"/api/v1/cases/{case_id}/supplier-rfqs/{srfq1['id']}",
        headers=headers,
        json={"status": "SENT_CONFIRMED"},
    )
    assert sent_res.status_code == 200
    assert sent_res.json()["status"] == "SENT_CONFIRMED"
    assert sent_res.json()["sent_confirmed_by"] is not None

    # Mark srfq2 OVERDUE -> creates SUPPLIER_REMINDER draft WITHOUT changing case status!
    overdue_res = tc.patch(
        f"/api/v1/cases/{case_id}/supplier-rfqs/{srfq2['id']}",
        headers=headers,
        json={"status": "OVERDUE"},
    )
    assert overdue_res.status_code == 200
    assert overdue_res.json()["status"] == "OVERDUE"
    assert overdue_res.json()["reminder_email_draft_id"] is not None

    case_after_overdue = tc.get(f"/api/v1/cases/{case_id}", headers=headers).json()
    assert case_after_overdue["status"] == "WAITING_SUPPLIER_QUOTES"
    draft_types = [d["draft_type"] for d in case_after_overdue["email_drafts"]]
    assert "SUPPLIER_REMINDER" in draft_types

    # Download SRFQ PDF and verify text via PyMuPDF
    srfq_pdf_res = tc.get(
        f"/api/v1/cases/{case_id}/supplier-rfqs/{srfq1['id']}/pdf",
        headers=headers,
    )
    assert srfq_pdf_res.status_code == 200
    assert srfq_pdf_res.headers["content-type"] == "application/pdf"
    assert srfq1["srfq_no"] in srfq_pdf_res.headers["content-disposition"]
    srfq_text = _extract_pdf_text(srfq_pdf_res.content)
    assert "TRADEFLOW" in srfq_text
    assert "Marine Parts Trading Co." in srfq_text
    assert "Busan, Republic of Korea" in srfq_text
    assert srfq1["srfq_no"] in srfq_text
    assert "HP-200" in srfq_text
    assert "Authorized Signature" in srfq_text
    assert "Status" not in srfq_text

    # 4) Seed Supplier Quotes -> Compare -> Select SUP-001
    case_items = (
        db_session.query(RfqCaseItem)
        .filter(RfqCaseItem.case_id == case_id)
        .order_by(RfqCaseItem.line_no.asc())
        .all()
    )
    sq1, sq2 = _seed_two_supplier_quotes(
        db_session,
        case_id=case_id,
        hp_item=case_items[0],
        bv_item=case_items[1],
    )

    cmp_res = tc.post(f"/api/v1/cases/{case_id}/supplier-quotes/compare", headers=headers)
    assert cmp_res.status_code == 200, cmp_res.text
    cmp_body = cmp_res.json()
    assert cmp_body["comparison_rule"] == "TOTAL_COST_ASC_THEN_LEAD_TIME_ASC"
    assert cmp_body["recommended_supplier_quote_id"] == sq1.id
    assert cmp_body["recommended_erp_supplier_code"] == "SUP-001"
    assert cmp_body["quotes"][0]["rank"] == 1
    assert cmp_body["quotes"][0]["total_cost"] == "3040.00"
    assert cmp_body["quotes"][0]["origin_mismatches"] == []
    assert cmp_body["quotes"][1]["rank"] == 2
    assert cmp_body["quotes"][1]["total_cost"] == "3050.00"
    assert cmp_body["quotes"][1]["origin_mismatches"] == [
        {"part_number": "HP-200", "master_origin": "Japan", "quoted_origin": "Germany"}
    ]

    sel_res = tc.post(
        f"/api/v1/cases/{case_id}/supplier-quotes/select",
        headers=headers,
        json={
            "selection_mode": "SINGLE",
            "supplier_quote_id": sq1.id,
            "selection_reason": "Lowest cost & shortest lead time",
        },
    )
    assert sel_res.status_code == 200, sel_res.text
    sel_body = sel_res.json()
    assert sel_body["selected_erp_supplier_code"] == "SUP-001"
    assert sel_body["selected_total_cost"] == "3040.00"
    assert sel_body["purchase_price_recorded_to_erp"] is False
    assert sel_body["ready_for_quotation"] is True

    # 5) Create Quotation (default 25% markup) -> Verify exact Decimal math!
    quo_res = tc.post(
        "/api/v1/quotations",
        headers=headers,
        json={"case_id": case_id},
    )
    assert quo_res.status_code == 201, quo_res.text
    quo = quo_res.json()
    assert quo["version"] == 1
    assert quo["applied_markup_rate"] == "25.00"
    assert quo["total_cost"] == "3040.00"
    assert quo["total_sell"] == "3800.00"
    assert quo["grand_total"] == "3800.00"
    assert quo["gross_profit"] == "760.00"
    assert quo["gross_margin_rate"] == "20.00"
    assert quo["min_gross_margin_rate"] == "15.00"
    assert quo["is_below_min_margin"] is False
    assert quo["required_approver_role"] == "STAFF"
    assert quo["delivery_lead_time_days"] == 28
    by_part = {item["part_number"]: item for item in quo["items"]}
    assert by_part["HP-200"]["unit_sell_price"] == "250.00"
    assert by_part["HP-200"]["line_total"] == "2500.00"
    assert by_part["BV-150"]["unit_sell_price"] == "65.00"
    assert by_part["BV-150"]["line_total"] == "1300.00"

    # Download Quotation PDF
    quo_pdf_res = tc.get(f"/api/v1/quotations/{quo['id']}/pdf", headers=headers)
    assert quo_pdf_res.status_code == 200
    assert quo_pdf_res.headers["content-type"] == "application/pdf"
    quo_text = _extract_pdf_text(quo_pdf_res.content)
    assert "TRADEFLOW" in quo_text
    assert quo["quotation_no"] in quo_text
    assert "3,800.00" in quo_text
    assert "2,500.00" in quo_text
    assert "1,300.00" in quo_text
    assert "8413.60" in quo_text
    assert "Japan" in quo_text
    assert "FOB Busan" in quo_text
    assert "28 days after order" in quo_text
    assert "supplier 21d" not in quo_text.lower()
    assert "supplier" not in quo_text.lower()
    assert "Authorized Signature" in quo_text

    # 6) Approve Quotation (STAFF OK since margin 20.00% >= 15.00%)
    app_res = tc.post(
        f"/api/v1/quotations/{quo['id']}/approve",
        headers=headers,
        json={"approval_comment": "Approved at 20% margin", "generate_reply_email_draft": True},
    )
    assert app_res.status_code == 200, app_res.text
    app_body = app_res.json()
    assert app_body["status"] == "APPROVED"
    assert app_body["case_status"] == "APPROVED"
    assert app_body["approved_role"] == "STAFF"
    assert app_body["reply_email_draft_id"] is not None

    # 7) Confirm Order (APPROVED -> ORDERED)
    ord_res = tc.post(f"/api/v1/cases/{case_id}/confirm-order", headers=headers)
    assert ord_res.status_code == 200, ord_res.text
    assert ord_res.json()["status"] == "ORDERED"
    assert ord_res.json()["has_procurement_items"] is True

    # Invoice blocked before PO is created (T12 guard)
    inv_blocked = tc.post(
        "/api/v1/invoices",
        headers=headers,
        json={"case_id": case_id, "shipment_date": "2027-01-08"},
    )
    assert inv_blocked.status_code == 409
    assert inv_blocked.json()["code"] == "PURCHASE_ORDER_REQUIRED"

    # 8) Create Purchase Order
    po_res = tc.post(
        "/api/v1/purchase-orders",
        headers=headers,
        json={
            "case_id": case_id,
            "expected_delivery_date": "2027-01-01",
            "notes": "Include mill test certificates",
        },
    )
    assert po_res.status_code == 201, po_res.text
    po_body = po_res.json()
    assert po_body["status"] in ("ERP_SYNCED", "ERP_SYNC_FAILED")
    assert po_body["total_amount"] == "3040.00"
    assert po_body["excluded_inventory_item_count"] == 0
    assert len(po_body["purchase_orders"]) == 1
    assert len(po_body["items"]) == 2
    # Verify RFC 4122 UUID
    parsed_uuid = uuid.UUID(po_body["idempotency_key"])
    assert parsed_uuid.version == 4

    # Duplicate PO blocked -> 409 DUPLICATE_PO
    dup_po = tc.post("/api/v1/purchase-orders", headers=headers, json={"case_id": case_id})
    assert dup_po.status_code == 409
    assert dup_po.json()["code"] == "DUPLICATE_PO"

    # Download PO PDF
    po_pdf_res = tc.get(f"/api/v1/purchase-orders/{po_body['id']}/pdf", headers=headers)
    assert po_pdf_res.status_code == 200
    assert po_pdf_res.headers["content-type"] == "application/pdf"
    po_text = _extract_pdf_text(po_pdf_res.content)
    assert "PURCHASE ORDER" in po_text
    assert po_body["po_no"] in po_text
    assert "3,040.00" in po_text
    assert "2,000.00" in po_text
    assert "1,040.00" in po_text
    assert "Demo Parts Supplier" in po_text
    assert "Idempotency Key" not in po_text
    assert po_body["idempotency_key"] not in po_text
    assert "Authorized Signature" in po_text

    # 9) Create Commercial Invoice (ORDERED -> INVOICED)
    inv_create_res = tc.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "case_id": case_id,
            "shipment_date": "2027-01-08",
            "vessel_or_flight": "MV BUSAN EXPRESS",
            "payment_terms": "T/T 30 days",
        },
    )
    assert inv_create_res.status_code == 201, inv_create_res.text
    inv_doc = inv_create_res.json()
    assert inv_doc["case_status"] == "INVOICED"
    assert inv_doc["subtotal_amount"] == "3800.00"
    assert inv_doc["total_amount"] == "3800.00"
    assert inv_doc["grand_total"] == "3800.00"
    assert inv_doc["shipment_date"] == "2027-01-08"

    # Duplicate invoice blocked -> 409 INVALID_STATE_TRANSITION (case is now INVOICED terminal)
    dup_inv = tc.post(
        "/api/v1/invoices",
        headers=headers,
        json={"case_id": case_id, "shipment_date": "2027-01-09"},
    )
    assert dup_inv.status_code == 409

    # Download Invoice PDF
    inv_pdf_res = tc.get(f"/api/v1/invoices/{inv_doc['id']}/pdf", headers=headers)
    assert inv_pdf_res.status_code == 200
    assert inv_pdf_res.headers["content-type"] == "application/pdf"
    inv_text = _extract_pdf_text(inv_pdf_res.content)
    assert "COMMERCIAL INVOICE" in inv_text
    assert inv_doc["invoice_no"] in inv_text
    assert "2027-01-08" in inv_text
    assert "MV BUSAN EXPRESS" in inv_text
    assert "3,800.00" in inv_text
    assert "2,500.00" in inv_text
    assert "1,300.00" in inv_text
    assert "8413.60" in inv_text
    assert "Authorized Signature" in inv_text


def test_low_margin_rbac_and_immutable_quotation_versioning(
    step5_client: tuple[TestClient, dict[str, dict[str, Any]]],
    db_session: Session,
    staff_token: str,
    manager_token: str,
) -> None:
    """Verify 15% markup (13.04% margin): STAFF 403, MANAGER blank comment 422, MANAGER ok."""
    tc, _inv = step5_client
    staff_h = {"Authorization": f"Bearer {staff_token}"}
    mgr_h = {"Authorization": f"Bearer {manager_token}"}

    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    # Create all-inventory case (SG-300 x 10 @ $18.00 = $180.00)
    case_res = tc.post(
        "/api/v1/cases",
        headers=staff_h,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [{"raw_part_number": "SG-300", "quantity": 10}],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]

    inv_res = tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=staff_h)
    assert inv_res.status_code == 200
    assert inv_res.json()["all_items_in_stock"] is True

    # v1 at 25% markup -> 20.00% margin
    v1_res = tc.post(
        "/api/v1/quotations",
        headers=staff_h,
        json={"case_id": case_id, "markup_rate": "25.00"},
    )
    assert v1_res.status_code == 201, v1_res.text
    v1 = v1_res.json()
    assert v1["version"] == 1
    assert v1["gross_margin_rate"] == "20.00"
    assert v1["is_below_min_margin"] is False

    # PATCH to 15% markup -> creates v2 with 13.04% margin (< 15.00%), marks v1 SUPERSEDED
    v2_res = tc.patch(
        f"/api/v1/quotations/{v1['id']}",
        headers=staff_h,
        json={"markup_rate": "15.00"},
    )
    assert v2_res.status_code == 200, v2_res.text
    v2 = v2_res.json()
    assert v2["id"] != v1["id"]
    assert v2["version"] == 2
    assert v2["quotation_no"] == f"{v1['quotation_no']}-v2"
    assert v2["gross_margin_rate"] == "13.04"
    assert v2["is_below_min_margin"] is True
    assert v2["required_approver_role"] == "MANAGER"

    # Confirm v1 is now SUPERSEDED
    v1_check = tc.get(f"/api/v1/quotations/{v1['id']}", headers=staff_h).json()
    assert v1_check["status"] == "SUPERSEDED"

    # STAFF attempting to approve low-margin v2 -> 403 MANAGER_APPROVAL_REQUIRED
    staff_app = tc.post(
        f"/api/v1/quotations/{v2['id']}/approve",
        headers=staff_h,
        json={"approval_comment": "Please approve"},
    )
    assert staff_app.status_code == 403
    assert staff_app.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    # MANAGER without comment -> 422 APPROVAL_COMMENT_REQUIRED
    mgr_blank = tc.post(
        f"/api/v1/quotations/{v2['id']}/approve",
        headers=mgr_h,
        json={"approval_comment": "   "},
    )
    assert mgr_blank.status_code == 422
    assert mgr_blank.json()["code"] == "APPROVAL_COMMENT_REQUIRED"

    # MANAGER with comment -> 200 OK
    mgr_ok = tc.post(
        f"/api/v1/quotations/{v2['id']}/approve",
        headers=mgr_h,
        json={"approval_comment": "Strategic repeat buyer exception approved"},
    )
    assert mgr_ok.status_code == 200, mgr_ok.text
    assert mgr_ok.json()["status"] == "APPROVED"
    assert mgr_ok.json()["approved_role"] == "MANAGER"
    assert mgr_ok.json()["case_status"] == "APPROVED"


def test_cif_manual_surcharge_guard_and_grand_total(
    step5_client: tuple[TestClient, dict[str, dict[str, Any]]],
    db_session: Session,
    staff_token: str,
) -> None:
    """Verify CIF requires manual surcharge confirmation before approval and adds to grand_total."""
    tc, _inv = step5_client
    headers = {"Authorization": f"Bearer {staff_token}"}

    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Pacific Vessel Services")
        .one()
    )

    case_res = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "CIF Port Klang",
            "port_of_discharge": "Port Klang",
            "items": [{"raw_part_number": "SG-300", "quantity": 10}],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]
    assert case_res.json()["requires_manual_surcharge"] is True
    assert case_res.json()["surcharge_confirmed"] is False

    tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=headers)

    # Create CIF quotation without confirming surcharge
    q1 = tc.post(
        "/api/v1/quotations",
        headers=headers,
        json={"case_id": case_id, "surcharge_amount": "0.00", "surcharge_confirmed": False},
    )
    assert q1.status_code == 201
    q1_body = q1.json()
    assert q1_body["requires_manual_surcharge"] is True
    assert q1_body["surcharge_confirmed"] is False

    # Approving without surcharge_confirmed -> 409 SURCHARGE_NOT_CONFIRMED
    blocked = tc.post(
        f"/api/v1/quotations/{q1_body['id']}/approve",
        headers=headers,
        json={"approval_comment": "Try approve"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "SURCHARGE_NOT_CONFIRMED"

    # PATCH quotation to input $450.00 freight/insurance surcharge & confirm
    q2_res = tc.patch(
        f"/api/v1/quotations/{q1_body['id']}",
        headers=headers,
        json={
            "surcharge_amount": "450.00",
            "surcharge_note": "Ocean Freight + Marine Insurance to Port Klang",
            "surcharge_confirmed": True,
        },
    )
    assert q2_res.status_code == 200, q2_res.text
    q2_body = q2_res.json()
    assert q2_body["total_sell"] == "225.00"
    assert q2_body["surcharge_amount"] == "450.00"
    assert q2_body["grand_total"] == "675.00"
    assert q2_body["gross_margin_rate"] == "20.00"  # Surcharge does NOT distort product margin!

    ok_res = tc.post(
        f"/api/v1/quotations/{q2_body['id']}/approve",
        headers=headers,
        json={"approval_comment": "CIF surcharge verified"},
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["case_status"] == "APPROVED"


def test_partial_stock_forbids_partial_shipment_and_mixed_procurement_po_filtering(
    step5_client: tuple[TestClient, dict[str, dict[str, Any]]],
    db_session: Session,
    staff_token: str,
) -> None:
    """Verify partial stock (qty=10, avail=4 -> full PROCUREMENT) & mixed PO excludes INVENTORY."""
    tc, inv_map = step5_client
    headers = {"Authorization": f"Bearer {staff_token}"}

    # Set HP-200 available_qty=4 (less than requested 10) -> MUST be full 10 PROCUREMENT
    inv_map["HP-200"] = {
        "product_id": 1,
        "part_number": "HP-200",
        "on_hand_qty": 4,
        "reserved_qty": 0,
        "available_qty": 4,
        "avg_purchase_price": "195.00",
    }

    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    # Case with HP-200 (qty 10, avail 4 -> PROCUREMENT) + SG-300 (qty 10, avail 100 -> INVENTORY)
    case_res = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [
                {"raw_part_number": "HP-200", "quantity": 10},
                {"raw_part_number": "SG-300", "quantity": 10},
            ],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]

    inv_res = tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=headers)
    assert inv_res.status_code == 200
    inv_body = inv_res.json()
    assert inv_body["all_items_in_stock"] is False
    assert inv_body["inventory_item_count"] == 1
    assert inv_body["procurement_item_count"] == 1
    by_part = {item["part_number"]: item for item in inv_body["items"]}
    assert by_part["HP-200"]["available_qty"] == 4
    assert by_part["HP-200"]["requested_qty"] == 10
    assert by_part["HP-200"]["fulfillment_source"] == "PROCUREMENT"
    assert by_part["HP-200"]["confirmed_unit_cost"] is None
    assert by_part["SG-300"]["fulfillment_source"] == "INVENTORY"
    assert by_part["SG-300"]["confirmed_unit_cost"] == "18.00"

    # Direct shortcut RECEIVED -> QUOTATION_PENDING_APPROVAL blocked because HP-200 is PROCUREMENT
    shortcut_blocked = tc.post(
        "/api/v1/quotations",
        headers=headers,
        json={"case_id": case_id},
    )
    assert shortcut_blocked.status_code == 409
    assert shortcut_blocked.json()["code"] == "INVALID_STATE_TRANSITION"

    # Create SRFQ -> only HP-200 included
    srfq_res = tc.post(f"/api/v1/cases/{case_id}/supplier-rfqs", headers=headers, json={})
    assert srfq_res.status_code == 201

    # Add supplier quote for HP-200 only ($200.00 x 10 = $2000.00)
    hp_item = (
        db_session.query(RfqCaseItem)
        .filter(RfqCaseItem.case_id == case_id, RfqCaseItem.raw_part_number == "HP-200")
        .one()
    )
    sq = SupplierQuote(
        case_id=case_id,
        erp_supplier_id=1,
        erp_supplier_code="SUP-001",
        supplier_name="Demo Parts Supplier",
        currency="USD",
        total_amount=Decimal("2000.00"),
        lead_time_days=21,
        is_complete_quote=True,
    )
    db_session.add(sq)
    db_session.flush()
    db_session.add(
        SupplierQuoteItem(
            supplier_quote_id=sq.id,
            case_item_id=hp_item.id,
            product_cache_id=hp_item.product_cache_id,
            quantity=10,
            unit_price=Decimal("200.00"),
            line_total=Decimal("2000.00"),
            quoted_origin="Japan",
            lead_time_days=21,
        )
    )
    db_session.commit()

    cmp_res = tc.post(f"/api/v1/cases/{case_id}/supplier-quotes/compare", headers=headers)
    assert cmp_res.status_code == 200
    assert cmp_res.json()["quotes"][0]["is_complete"] is True

    sel_res = tc.post(
        f"/api/v1/cases/{case_id}/supplier-quotes/select",
        headers=headers,
        json={"selection_mode": "SINGLE", "supplier_quote_id": sq.id},
    )
    assert sel_res.status_code == 200

    # Quotation includes BOTH HP-200 ($2500) + SG-300 ($225) = $2725.00
    quo_res = tc.post("/api/v1/quotations", headers=headers, json={"case_id": case_id})
    assert quo_res.status_code == 201
    quo = quo_res.json()
    assert len(quo["items"]) == 2
    assert quo["total_cost"] == "2180.00"
    assert quo["total_sell"] == "2725.00"

    tc.post(f"/api/v1/quotations/{quo['id']}/approve", headers=headers, json={})
    tc.post(f"/api/v1/cases/{case_id}/confirm-order", headers=headers)

    # PO MUST include ONLY HP-200 (full 10 EA) and exclude SG-300 (INVENTORY)!
    po_res = tc.post("/api/v1/purchase-orders", headers=headers, json={"case_id": case_id})
    assert po_res.status_code == 201, po_res.text
    po_body = po_res.json()
    assert po_body["excluded_inventory_item_count"] == 1
    assert len(po_body["items"]) == 1
    assert po_body["items"][0]["part_number"] == "HP-200"
    assert po_body["items"][0]["quantity"] == 10
    assert po_body["total_amount"] == "2000.00"

    # Commercial Invoice includes BOTH HP-200 and SG-300
    inv_doc = tc.post(
        "/api/v1/invoices",
        headers=headers,
        json={"case_id": case_id, "shipment_date": "2027-01-15"},
    )
    assert inv_doc.status_code == 201
    assert len(inv_doc.json()["items"]) == 2
    assert inv_doc.json()["total_amount"] == "2725.00"


def test_all_inventory_shortcut_and_po_409_no_procurement_items(
    step5_client: tuple[TestClient, dict[str, dict[str, Any]]],
    db_session: Session,
    staff_token: str,
) -> None:
    """Verify all-inventory shortcut skips SRFQ & PO and PO returns 409 NO_PROCUREMENT_ITEMS."""
    tc, _inv = step5_client
    headers = {"Authorization": f"Bearer {staff_token}"}

    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    case_res = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [
                {"raw_part_number": "SG-300", "quantity": 10},
                {"raw_part_number": "HP-200A-KIT", "quantity": 5},
            ],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]

    inv_res = tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=headers)
    assert inv_res.status_code == 200
    assert inv_res.json()["all_items_in_stock"] is True

    # Direct shortcut RECEIVED -> QUOTATION_PENDING_APPROVAL
    quo_res = tc.post("/api/v1/quotations", headers=headers, json={"case_id": case_id})
    assert quo_res.status_code == 201, quo_res.text
    quo = quo_res.json()
    # cost = 10*18 + 5*80 = 580.00, 25% markup -> 725.00
    assert quo["total_cost"] == "580.00"
    assert quo["total_sell"] == "725.00"
    assert quo["delivery_lead_time_days"] == 7

    tc.post(f"/api/v1/quotations/{quo['id']}/approve", headers=headers, json={})
    ord_res = tc.post(f"/api/v1/cases/{case_id}/confirm-order", headers=headers)
    assert ord_res.status_code == 200
    assert ord_res.json()["has_procurement_items"] is False

    # PO creation MUST return 409 NO_PROCUREMENT_ITEMS
    po_res = tc.post("/api/v1/purchase-orders", headers=headers, json={"case_id": case_id})
    assert po_res.status_code == 409
    assert po_res.json()["code"] == "NO_PROCUREMENT_ITEMS"

    # Commercial Invoice succeeds directly without PO
    inv_doc = tc.post(
        "/api/v1/invoices",
        headers=headers,
        json={"case_id": case_id, "shipment_date": "2027-01-12"},
    )
    assert inv_doc.status_code == 201
    assert inv_doc.json()["case_status"] == "INVOICED"


def test_split_supplier_selection_creates_multiple_pos_and_cancel_rbac(
    step5_client: tuple[TestClient, dict[str, dict[str, Any]]],
    db_session: Session,
    staff_token: str,
    manager_token: str,
) -> None:
    """Verify SPLIT selection produces 2 POs (1 per supplier) and ORDERED+ERP_SYNCED cancel RBAC."""
    tc, _inv = step5_client
    staff_h = {"Authorization": f"Bearer {staff_token}"}
    mgr_h = {"Authorization": f"Bearer {manager_token}"}

    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    case_res = tc.post(
        "/api/v1/cases",
        headers=staff_h,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [
                {"raw_part_number": "HP-200", "quantity": 10},
                {"raw_part_number": "BV-150", "quantity": 20},
            ],
        },
    )
    case_id = case_res.json()["id"]
    tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=staff_h)
    tc.post(f"/api/v1/cases/{case_id}/supplier-rfqs", headers=staff_h, json={})

    case_items = (
        db_session.query(RfqCaseItem)
        .filter(RfqCaseItem.case_id == case_id)
        .order_by(RfqCaseItem.line_no.asc())
        .all()
    )
    sq1, sq2 = _seed_two_supplier_quotes(
        db_session,
        case_id=case_id,
        hp_item=case_items[0],
        bv_item=case_items[1],
    )
    sq1_hp = (
        db_session.query(SupplierQuoteItem)
        .filter(
            SupplierQuoteItem.supplier_quote_id == sq1.id,
            SupplierQuoteItem.case_item_id == case_items[0].id,
        )
        .one()
    )
    sq2_bv = (
        db_session.query(SupplierQuoteItem)
        .filter(
            SupplierQuoteItem.supplier_quote_id == sq2.id,
            SupplierQuoteItem.case_item_id == case_items[1].id,
        )
        .one()
    )

    # SPLIT selection: HP-200 from SUP-001 ($200x10=$2000) + BV-150 from SUP-002 ($50x20=$1000)
    sel = tc.post(
        f"/api/v1/cases/{case_id}/supplier-quotes/select",
        headers=staff_h,
        json={
            "selection_mode": "SPLIT",
            "item_selections": [
                {"case_item_id": case_items[0].id, "supplier_quote_item_id": sq1_hp.id},
                {"case_item_id": case_items[1].id, "supplier_quote_item_id": sq2_bv.id},
            ],
        },
    )
    assert sel.status_code == 200, sel.text
    assert sel.json()["selection_mode"] == "SPLIT"
    assert sel.json()["selected_total_cost"] == "3000.00"

    quo = tc.post("/api/v1/quotations", headers=staff_h, json={"case_id": case_id}).json()
    assert quo["total_cost"] == "3000.00"
    assert quo["total_sell"] == "3750.00"

    # Reject quotation (keep case open), then revise & approve
    rej = tc.post(
        f"/api/v1/quotations/{quo['id']}/reject",
        headers=staff_h,
        json={"reject_reason": "Adjust payment terms", "cancel_case": False},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "REJECTED"
    assert rej.json()["case_status"] == "QUOTATION_PENDING_APPROVAL"

    quo_v2 = tc.patch(
        f"/api/v1/quotations/{quo['id']}",
        headers=staff_h,
        json={"payment_terms": "T/T 15 days"},
    ).json()
    assert quo_v2["version"] == 2
    tc.post(f"/api/v1/quotations/{quo_v2['id']}/approve", headers=staff_h, json={})
    tc.post(f"/api/v1/cases/{case_id}/confirm-order", headers=staff_h)

    po_res = tc.post("/api/v1/purchase-orders", headers=staff_h, json={"case_id": case_id})
    assert po_res.status_code == 201, po_res.text
    po_body = po_res.json()
    assert len(po_body["purchase_orders"]) == 2
    po_by_sup = {p["erp_supplier_code"]: p for p in po_body["purchase_orders"]}
    assert po_by_sup["SUP-001"]["total_amount"] == "2000.00"
    assert po_by_sup["SUP-002"]["total_amount"] == "1000.00"

    # Simulate one PO synced to ERP -> STAFF cannot cancel ORDERED case; MANAGER can!
    po_row = db_session.query(PurchaseOrder).filter(PurchaseOrder.id == po_body["id"]).one()
    po_row.status = "ERP_SYNCED"
    db_session.add(po_row)
    db_session.commit()

    staff_cancel = tc.post(
        f"/api/v1/cases/{case_id}/cancel",
        headers=staff_h,
        json={"cancel_reason": "Customer cancelled"},
    )
    assert staff_cancel.status_code == 403
    assert staff_cancel.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    mgr_cancel = tc.post(
        f"/api/v1/cases/{case_id}/cancel",
        headers=mgr_h,
        json={"cancel_reason": "Customer cancelled after ERP PO"},
    )
    assert mgr_cancel.status_code == 200
    assert mgr_cancel.json()["status"] == "CANCELLED"

    # Verify previous_status was preserved at cancellation
    cancelled_detail = tc.get(f"/api/v1/cases/{case_id}", headers=mgr_h).json()
    assert cancelled_detail["previous_status"] == "ORDERED"


def test_review_major1_customer_active_and_case_mutation_guards(
    step5_client: tuple[TestClient, dict[str, dict[str, Any]]],
    db_session: Session,
    staff_token: str,
    manager_token: str,
) -> None:
    """Verify DRAFT/unlinked customer blocks quotation, invoice, NEW_CUSTOMER clarification, and
    PATCH /cases on APPROVED/ORDERED returns 409."""
    tc, _inv = step5_client
    staff_h = {"Authorization": f"Bearer {staff_token}"}
    mgr_h = {"Authorization": f"Bearer {manager_token}"}

    # 1) Create DRAFT customer via STAFF
    draft_cust_res = tc.post(
        "/api/v1/customers",
        headers=staff_h,
        json={
            "company_name": "Nordic Draft Shipping AS",
            "country": "Norway",
            "contact_email": "buyer@nordicdraft.example",
        },
    )
    assert draft_cust_res.status_code == 201
    draft_cust_id = draft_cust_res.json()["id"]
    assert draft_cust_res.json()["status"] == "DRAFT"

    # 2) Case with NO customer linked -> POST /quotations blocked (409 CUSTOMER_NOT_ACTIVE)
    unlinked_case_res = tc.post(
        "/api/v1/cases",
        headers=staff_h,
        json={
            "customer_name": "Unknown Buyer Ltd",
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [{"raw_part_number": "SG-300", "quantity": 5}],
        },
    )
    assert unlinked_case_res.status_code == 201
    unlinked_case_id = unlinked_case_res.json()["id"]
    assert tc.post(
        f"/api/v1/cases/{unlinked_case_id}/check-inventory",
        headers=staff_h,
    ).status_code == 200

    quo_unlinked = tc.post(
        "/api/v1/quotations",
        headers=staff_h,
        json={"case_id": unlinked_case_id},
    )
    assert quo_unlinked.status_code == 409
    assert quo_unlinked.json()["code"] == "CUSTOMER_NOT_ACTIVE"

    # 3) Link DRAFT customer (allowed while RECEIVED), then NEW_CUSTOMER clarification blocked
    patch_draft = tc.patch(
        f"/api/v1/cases/{unlinked_case_id}",
        headers=staff_h,
        json={"customer_id": draft_cust_id},
    )
    assert patch_draft.status_code == 200

    # Quotation with DRAFT customer -> 409 CUSTOMER_NOT_ACTIVE
    quo_draft = tc.post(
        "/api/v1/quotations",
        headers=staff_h,
        json={"case_id": unlinked_case_id},
    )
    assert quo_draft.status_code == 409
    assert quo_draft.json()["code"] == "CUSTOMER_NOT_ACTIVE"

    # Create NEW_CUSTOMER clarification & pause case -> answer fails while DRAFT
    case_row = db_session.query(RfqCase).filter(RfqCase.id == unlinked_case_id).one()
    case_row.previous_status = CaseStatus.RECEIVED
    case_row.status = CaseStatus.NEEDS_CLARIFICATION
    clar = PendingClarification(
        case_id=unlinked_case_id,
        clarification_type="NEW_CUSTOMER",
        question_text="Approve Nordic Draft Shipping AS",
        status="PENDING",
    )
    db_session.add_all([case_row, clar])
    db_session.commit()

    ans_blocked = tc.post(
        f"/api/v1/cases/{unlinked_case_id}/clarifications/{clar.id}/answer",
        headers=staff_h,
        json={"comment": "Trying to bypass approval"},
    )
    assert ans_blocked.status_code == 409
    assert ans_blocked.json()["code"] == "CUSTOMER_NOT_ACTIVE"

    # MANAGER approves DRAFT customer -> clarification answer now succeeds & restores RECEIVED
    assert tc.post(
        f"/api/v1/customers/{draft_cust_id}/approve",
        headers=mgr_h,
        json={"default_payment_terms": "30% Advance, 70% Prior to Shipment"},
    ).status_code == 200

    ans_ok = tc.post(
        f"/api/v1/cases/{unlinked_case_id}/clarifications/{clar.id}/answer",
        headers=staff_h,
        json={"comment": "Customer approved by manager"},
    )
    assert ans_ok.status_code == 200
    assert ans_ok.json()["restored_status"] == "RECEIVED"
    assert ans_ok.json()["case_status"] == "RECEIVED"

    # 4) Progress to APPROVED & ORDERED -> PATCH /cases/{id} MUST return 409
    quo = tc.post(
        "/api/v1/quotations",
        headers=staff_h,
        json={"case_id": unlinked_case_id},
    )
    assert quo.status_code == 201
    quo_body = quo.json()
    assert quo_body["items"][0]["line_no"] == 1
    assert quo_body["items"][0]["unit"] == "EA"

    assert tc.post(
        f"/api/v1/quotations/{quo_body['id']}/approve",
        headers=staff_h,
        json={},
    ).status_code == 200

    patch_approved = tc.patch(
        f"/api/v1/cases/{unlinked_case_id}",
        headers=staff_h,
        json={"incoterms": "CIF Rotterdam"},
    )
    assert patch_approved.status_code == 409
    assert patch_approved.json()["code"] == "INVALID_STATE_TRANSITION"

    assert tc.post(
        f"/api/v1/cases/{unlinked_case_id}/confirm-order",
        headers=staff_h,
    ).status_code == 200

    patch_ordered = tc.patch(
        f"/api/v1/cases/{unlinked_case_id}",
        headers=staff_h,
        json={"port_of_discharge": "Rotterdam"},
    )
    assert patch_ordered.status_code == 409
    assert patch_ordered.json()["code"] == "INVALID_STATE_TRANSITION"

    # If customer becomes INACTIVE before invoice -> POST /invoices returns 409 CUSTOMER_NOT_ACTIVE
    cust_row = db_session.query(Customer).filter(Customer.id == draft_cust_id).one()
    cust_row.status = "INACTIVE"
    db_session.add(cust_row)
    db_session.commit()

    inv_inactive = tc.post(
        "/api/v1/invoices",
        headers=staff_h,
        json={"case_id": unlinked_case_id, "shipment_date": "2027-01-20"},
    )
    assert inv_inactive.status_code == 409
    assert inv_inactive.json()["code"] == "CUSTOMER_NOT_ACTIVE"

    # Reactivate customer -> Invoice succeeds and exposes issued_at
    cust_row.status = "ACTIVE"
    db_session.add(cust_row)
    db_session.commit()

    inv_ok = tc.post(
        "/api/v1/invoices",
        headers=staff_h,
        json={"case_id": unlinked_case_id, "shipment_date": "2027-01-20"},
    )
    assert inv_ok.status_code == 201
    assert inv_ok.json()["issued_at"] is not None


def test_review_major2_major3_and_pdf_control_chars(
    step5_client: tuple[TestClient, dict[str, dict[str, Any]]],
    db_session: Session,
    staff_token: str,
) -> None:
    """Verify Major #2 (stale re-selection/inventory check, SPLIT non-procurement),
    Major #3 (0-SRFQ whitespace codes, terminal SRFQ/compare blocks), and PDF XML control chars."""
    tc, _inv = step5_client
    headers = {"Authorization": f"Bearer {staff_token}"}

    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    # Mixed case: HP-200 (PROCUREMENT) + SG-300 (INVENTORY)
    case_res = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [
                {"raw_part_number": "HP-200", "quantity": 10},
                {"raw_part_number": "SG-300", "quantity": 5},
            ],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]
    tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=headers)

    # Whitespace-only supplier_codes MUST fail with 422 and NOT transition case status!
    blank_srfq = tc.post(
        f"/api/v1/cases/{case_id}/supplier-rfqs",
        headers=headers,
        json={"supplier_codes": ["   "]},
    )
    assert blank_srfq.status_code == 422
    assert blank_srfq.json()["code"] == "NO_SUPPLIERS_SELECTED"
    assert tc.get(f"/api/v1/cases/{case_id}", headers=headers).json()["status"] == "RECEIVED"

    # Valid SRFQ -> WAITING_SUPPLIER_QUOTES
    srfq_res = tc.post(f"/api/v1/cases/{case_id}/supplier-rfqs", headers=headers, json={})
    assert srfq_res.status_code == 201
    srfq_id = srfq_res.json()["created_srfqs"][0]["id"]

    # Seed supplier quote with quote items for BOTH HP-200 and SG-300
    items = (
        db_session.query(RfqCaseItem)
        .filter(RfqCaseItem.case_id == case_id)
        .order_by(RfqCaseItem.line_no.asc())
        .all()
    )
    hp_item, sg_item = items[0], items[1]
    sq = SupplierQuote(
        case_id=case_id,
        erp_supplier_id=1,
        erp_supplier_code="SUP-001",
        supplier_name="Demo Parts Supplier",
        currency="USD",
        total_amount=Decimal("2090.00"),
        lead_time_days=21,
        is_complete_quote=True,
    )
    db_session.add(sq)
    db_session.flush()
    sqi_hp = SupplierQuoteItem(
        supplier_quote_id=sq.id,
        case_item_id=hp_item.id,
        product_cache_id=hp_item.product_cache_id,
        quantity=10,
        unit_price=Decimal("200.00"),
        line_total=Decimal("2000.00"),
        quoted_origin="Japan",
    )
    sqi_sg = SupplierQuoteItem(
        supplier_quote_id=sq.id,
        case_item_id=sg_item.id,
        product_cache_id=sg_item.product_cache_id,
        quantity=5,
        unit_price=Decimal("18.00"),
        line_total=Decimal("90.00"),
        quoted_origin="Republic of Korea",
    )
    db_session.add_all([sqi_hp, sqi_sg])
    db_session.commit()

    # SPLIT mode referencing an INVENTORY item (SG-300) MUST return 422 NON_PROCUREMENT_ITEM
    bad_split = tc.post(
        f"/api/v1/cases/{case_id}/supplier-quotes/select",
        headers=headers,
        json={
            "selection_mode": "SPLIT",
            "item_selections": [
                {"case_item_id": hp_item.id, "supplier_quote_item_id": sqi_hp.id},
                {"case_item_id": sg_item.id, "supplier_quote_item_id": sqi_sg.id},
            ],
        },
    )
    assert bad_split.status_code == 422
    assert bad_split.json()["code"] == "NON_PROCUREMENT_ITEM"

    # Valid SINGLE selection -> marks SRFQ as QUOTED
    assert tc.post(
        f"/api/v1/cases/{case_id}/supplier-quotes/select",
        headers=headers,
        json={"selection_mode": "SINGLE", "supplier_quote_id": sq.id},
    ).status_code == 200

    # Mutating an already QUOTED SRFQ -> 409
    quoted_srfq_patch = tc.patch(
        f"/api/v1/cases/{case_id}/supplier-rfqs/{srfq_id}",
        headers=headers,
        json={"status": "OVERDUE"},
    )
    assert quoted_srfq_patch.status_code == 409

    # Create quotation -> QUOTATION_PENDING_APPROVAL
    quo = tc.post("/api/v1/quotations", headers=headers, json={"case_id": case_id})
    assert quo.status_code == 201
    quo_id = quo.json()["id"]

    # Select and check-inventory are blocked during QUOTATION_PENDING_APPROVAL -> 409
    reselect = tc.post(
        f"/api/v1/cases/{case_id}/supplier-quotes/select",
        headers=headers,
        json={"selection_mode": "SINGLE", "supplier_quote_id": sq.id},
    )
    assert reselect.status_code == 409

    recheck = tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=headers)
    assert recheck.status_code == 409

    # Approve -> Order -> PO with illegal XML control chars (\x00, \x0b) in notes -> valid PDF!
    assert (
        tc.post(f"/api/v1/quotations/{quo_id}/approve", headers=headers, json={}).status_code
        == 200
    )
    assert tc.post(f"/api/v1/cases/{case_id}/confirm-order", headers=headers).status_code == 200

    po = tc.post(
        "/api/v1/purchase-orders",
        headers=headers,
        json={"case_id": case_id, "notes": "Urgent\x00delivery\x0bwith <certs> & seal"},
    )
    assert po.status_code == 201, po.text
    po_pdf = tc.get(f"/api/v1/purchase-orders/{po.json()['id']}/pdf", headers=headers)
    assert po_pdf.status_code == 200
    po_text = _extract_pdf_text(po_pdf.content)
    assert "Urgentdeliverywith <certs> & seal" in po_text

    # Issue invoice -> INVOICED (terminal)
    inv_res = tc.post(
        "/api/v1/invoices",
        headers=headers,
        json={"case_id": case_id, "shipment_date": "2027-02-10"},
    )
    assert inv_res.status_code == 201

    # Compare supplier quotes and PATCH SRFQ on terminal INVOICED case -> 409
    assert tc.post(
        f"/api/v1/cases/{case_id}/supplier-quotes/compare",
        headers=headers,
    ).status_code == 409
    assert tc.patch(
        f"/api/v1/cases/{case_id}/supplier-rfqs/{srfq_id}",
        headers=headers,
        json={"status": "CANCELLED"},
    ).status_code == 409


def test_fob_reversion_surcharge_reset_and_fob_surcharge_rejection(
    step5_client: tuple[TestClient, dict[str, dict[str, Any]]],
    db_session: Session,
    staff_token: str,
) -> None:
    """Verify reverting CIF -> FOB resets surcharge & case fields, and FOB rejects >0 surcharge."""
    tc, _inv = step5_client
    headers = {"Authorization": f"Bearer {staff_token}"}

    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    # All-inventory procurement-free case with SG-300 x 10 ($180 cost -> $225 sell at 25% markup)
    case_res = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "CIF Singapore",
            "port_of_discharge": "Singapore",
            "items": [{"raw_part_number": "SG-300", "quantity": 10}],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]
    assert tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=headers).status_code == 200

    # Create CIF quotation v1 with $150.00 confirmed surcharge -> grand_total = $375.00
    q1_res = tc.post(
        "/api/v1/quotations",
        headers=headers,
        json={
            "case_id": case_id,
            "incoterms": "CIF Singapore",
            "surcharge_amount": "150.00",
            "surcharge_note": "Ocean freight & insurance",
            "surcharge_confirmed": True,
        },
    )
    assert q1_res.status_code == 201, q1_res.text
    q1 = q1_res.json()
    assert q1["version"] == 1
    assert q1["requires_manual_surcharge"] is True
    assert q1["surcharge_amount"] == "150.00"
    assert q1["surcharge_confirmed"] is True
    assert q1["total_sell"] == "225.00"
    assert q1["grand_total"] == "375.00"

    # Explicit positive surcharge on FOB via PATCH -> 422 SURCHARGE_NOT_ALLOWED_FOR_FOB
    bad_patch = tc.patch(
        f"/api/v1/quotations/{q1['id']}",
        headers=headers,
        json={"incoterms": "FOB Busan", "surcharge_amount": "50.00"},
    )
    assert bad_patch.status_code == 422
    assert bad_patch.json()["code"] == "SURCHARGE_NOT_ALLOWED_FOR_FOB"

    # Explicit positive surcharge on FOB via POST -> 422 SURCHARGE_NOT_ALLOWED_FOR_FOB
    bad_post = tc.post(
        "/api/v1/quotations",
        headers=headers,
        json={"case_id": case_id, "incoterms": "FOB Busan", "surcharge_amount": "25.00"},
    )
    assert bad_post.status_code == 422
    assert bad_post.json()["code"] == "SURCHARGE_NOT_ALLOWED_FOR_FOB"

    # Confirm q1 was NOT superseded by the rejected validation attempts
    q1_still_pending = tc.get(f"/api/v1/quotations/{q1['id']}", headers=headers).json()
    assert q1_still_pending["status"] == "PENDING_APPROVAL"

    # PATCH reverting from CIF Singapore back to FOB Busan -> resets surcharge cleanly!
    q2_res = tc.patch(
        f"/api/v1/quotations/{q1['id']}",
        headers=headers,
        json={"incoterms": "FOB Busan"},
    )
    assert q2_res.status_code == 200, q2_res.text
    q2 = q2_res.json()
    assert q2["version"] == 2
    assert q2["incoterms"] == "FOB Busan"
    assert q2["requires_manual_surcharge"] is False
    assert q2["surcharge_amount"] == "0.00"
    assert q2["surcharge_note"] is None
    assert q2["surcharge_confirmed"] is False
    assert q2["total_sell"] == "225.00"
    assert q2["grand_total"] == "225.00"

    # Verify case row was also reset to FOB / 0.00 / None / False
    case_detail = tc.get(f"/api/v1/cases/{case_id}", headers=headers).json()
    assert case_detail["incoterms"] == "FOB Busan"
    assert case_detail["requires_manual_surcharge"] is False
    assert case_detail["surcharge_amount"] == "0.00"
    assert case_detail["surcharge_note"] is None
    assert case_detail["surcharge_confirmed"] is False

    # Approving reverted FOB quotation succeeds even with surcharge_confirmed=False
    app_res = tc.post(
        f"/api/v1/quotations/{q2['id']}/approve",
        headers=headers,
        json={"approval_comment": "FOB reverted cleanly"},
    )
    assert app_res.status_code == 200, app_res.text
    assert app_res.json()["case_status"] == "APPROVED"

    # Also verify POST /quotations reverting a CIF case directly to FOB resets surcharge
    c2_res = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "CIF Singapore",
            "port_of_discharge": "Singapore",
            "surcharge_amount": "150.00",
            "surcharge_note": "Initial CIF freight",
            "surcharge_confirmed": True,
            "items": [{"raw_part_number": "SG-300", "quantity": 10}],
        },
    )
    assert c2_res.status_code == 201
    c2_id = c2_res.json()["id"]
    assert tc.post(f"/api/v1/cases/{c2_id}/check-inventory", headers=headers).status_code == 200

    post_fob = tc.post(
        "/api/v1/quotations",
        headers=headers,
        json={"case_id": c2_id, "incoterms": "FOB Busan"},
    )
    assert post_fob.status_code == 201, post_fob.text
    pf = post_fob.json()
    assert pf["requires_manual_surcharge"] is False
    assert pf["surcharge_amount"] == "0.00"
    assert pf["surcharge_note"] is None
    assert pf["surcharge_confirmed"] is False
    assert pf["grand_total"] == pf["total_sell"] == "225.00"


def test_strict_quotation_schemas_noop_version_preservation_and_reject_previous_status(
    step5_client: tuple[TestClient, dict[str, dict[str, Any]]],
    db_session: Session,
    staff_token: str,
) -> None:
    """Verify extra='forbid' on quotation schemas, no-op version preservation, valid_until
    preservation, REJECTED revision versioning, and reject(cancel_case=True) previous_status."""
    tc, _inv = step5_client
    headers = {"Authorization": f"Bearer {staff_token}"}

    customer = (
        db_session.query(Customer)
        .filter(Customer.company_name == "Ocean Marine Engineering")
        .one()
    )

    case_res = tc.post(
        "/api/v1/cases",
        headers=headers,
        json={
            "customer_id": customer.id,
            "incoterms": "FOB Busan",
            "port_of_discharge": "Singapore",
            "items": [{"raw_part_number": "SG-300", "quantity": 10}],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]
    assert tc.post(f"/api/v1/cases/{case_id}/check-inventory", headers=headers).status_code == 200

    # 1) Unknown fields rejected with 422 on POST /quotations
    extra_create = tc.post(
        "/api/v1/quotations",
        headers=headers,
        json={"case_id": case_id, "unknown_field": "nope"},
    )
    assert extra_create.status_code == 422

    # Create v1 with custom validity_days=45
    v1_res = tc.post(
        "/api/v1/quotations",
        headers=headers,
        json={"case_id": case_id, "validity_days": 45},
    )
    assert v1_res.status_code == 201, v1_res.text
    v1 = v1_res.json()
    assert v1["version"] == 1

    # Also verify in-stock Quotation PDF strips "(in-stock inspection/shipping 7d)"
    in_stock_pdf = tc.get(f"/api/v1/quotations/{v1['id']}/pdf", headers=headers)
    assert in_stock_pdf.status_code == 200
    in_stock_text = _extract_pdf_text(in_stock_pdf.content)
    assert "7 days after order" in in_stock_text
    assert "in-stock inspection/shipping" not in in_stock_text.lower()
    assert "supplier" not in in_stock_text.lower()

    # Unknown fields rejected with 422 on PATCH, approve, reject
    assert (
        tc.patch(
            f"/api/v1/quotations/{v1['id']}",
            headers=headers,
            json={"bogus_key": 123},
        ).status_code
        == 422
    )
    assert (
        tc.post(
            f"/api/v1/quotations/{v1['id']}/approve",
            headers=headers,
            json={"approval_comment": "ok", "extra_flag": True},
        ).status_code
        == 422
    )
    assert (
        tc.post(
            f"/api/v1/quotations/{v1['id']}/reject",
            headers=headers,
            json={"reject_reason": "test", "extra_flag": True},
        ).status_code
        == 422
    )

    # 2) No-op PATCH ({} and identical values) preserves v1 without superseding
    noop_patch = tc.patch(f"/api/v1/quotations/{v1['id']}", headers=headers, json={})
    assert noop_patch.status_code == 200, noop_patch.text
    assert noop_patch.json()["id"] == v1["id"]
    assert noop_patch.json()["version"] == 1
    assert noop_patch.json()["valid_until"] == v1["valid_until"]
    assert noop_patch.json()["status"] == "PENDING_APPROVAL"

    # 3) No-op repeat POST returns existing active v1 without superseding or incrementing version
    noop_post = tc.post("/api/v1/quotations", headers=headers, json={"case_id": case_id})
    assert noop_post.status_code in (200, 201), noop_post.text
    assert noop_post.json()["id"] == v1["id"]
    assert noop_post.json()["version"] == 1
    assert noop_post.json()["status"] == "PENDING_APPROVAL"

    # 4) PATCH changing payment_terms with validity_days omitted preserves v1.valid_until
    v2_res = tc.patch(
        f"/api/v1/quotations/{v1['id']}",
        headers=headers,
        json={"payment_terms": "T/T 15 days"},
    )
    assert v2_res.status_code == 200, v2_res.text
    v2 = v2_res.json()
    assert v2["id"] != v1["id"]
    assert v2["version"] == 2
    assert v2["valid_until"] == v1["valid_until"]
    assert v2["payment_terms"] == "T/T 15 days"

    # 5) Revising a REJECTED quotation with {} MUST create a new active PENDING_APPROVAL version!
    rej_open = tc.post(
        f"/api/v1/quotations/{v2['id']}/reject",
        headers=headers,
        json={"reject_reason": "Re-issue after internal review", "cancel_case": False},
    )
    assert rej_open.status_code == 200
    assert rej_open.json()["status"] == "REJECTED"

    v3_res = tc.patch(f"/api/v1/quotations/{v2['id']}", headers=headers, json={})
    assert v3_res.status_code == 200, v3_res.text
    v3 = v3_res.json()
    assert v3["id"] != v2["id"]
    assert v3["version"] == 3
    assert v3["status"] == "PENDING_APPROVAL"
    assert v3["valid_until"] == v2["valid_until"]

    # 6) Reject with cancel_case=True records case.previous_status before setting CANCELLED
    rej_cancel = tc.post(
        f"/api/v1/quotations/{v3['id']}/reject",
        headers=headers,
        json={"reject_reason": "Customer withdrew inquiry", "cancel_case": True},
    )
    assert rej_cancel.status_code == 200, rej_cancel.text
    assert rej_cancel.json()["case_status"] == "CANCELLED"

    case_after = tc.get(f"/api/v1/cases/{case_id}", headers=headers).json()
    assert case_after["status"] == "CANCELLED"
    assert case_after["previous_status"] == "QUOTATION_PENDING_APPROVAL"


