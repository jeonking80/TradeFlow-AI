"""ReportLab maritime B2B PDF generation service for SRFQ, Quotation, PO, and Commercial Invoice."""

from __future__ import annotations

import io
import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.config import get_settings
from app.models.cases import RfqCase
from app.models.master import Customer
from app.models.procurement import SupplierRfq
from app.models.trade_docs import (
    CommercialInvoice,
    PurchaseOrder,
    PurchaseOrderItem,
    Quotation,
    QuotationItem,
)
from app.services.pricing_service import q2

ISSUER_BRAND = "TRADEFLOW"
ISSUER_COMPANY = "Marine Parts Trading Co."
ISSUER_LOCATION = "Busan, Republic of Korea"

NAVY = colors.HexColor("#0F2942")
ACCENT_BLUE = colors.HexColor("#1E40AF")
SLATE_TEXT = colors.HexColor("#1E293B")
MUTED_TEXT = colors.HexColor("#475569")
LIGHT_BG = colors.HexColor("#F1F5F9")
BORDER_COLOR = colors.HexColor("#CBD5E1")
WARN_BG = colors.HexColor("#FEF3C7")

_SAFE_DOC_NO_RE = re.compile(r"[^A-Za-z0-9_.-]+")
_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_INTERNAL_LEAD_TIME_PAREN_RE = re.compile(
    r"\s*\([^)]*(?:supplier|inspection/shipping|in-stock)[^)]*\)",
    re.IGNORECASE,
)


def _fmt_pdf_money(value: Decimal | str | int | float | None) -> str:
    """Format a monetary amount with thousands separator and 2 decimals for PDFs."""
    if value is None:
        return "0.00"
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        if not cleaned:
            return "0.00"
        return f"{q2(cleaned):,.2f}"
    return f"{q2(value):,.2f}"


def _format_customer_delivery_terms(delivery_terms: str | None) -> str:
    """Strip internal supplier/buffer breakdowns from customer Quotation PDF delivery text."""
    if not delivery_terms:
        return "-"
    cleaned = _INTERNAL_LEAD_TIME_PAREN_RE.sub("", delivery_terms).strip()
    if "supplier" in cleaned.lower():
        cleaned = re.sub(r"\s*\([^)]*\)", "", cleaned).strip()
        cleaned = re.sub(r"\bsupplier\b", "", cleaned, flags=re.IGNORECASE).strip()
    return re.sub(r"\s{2,}", " ", cleaned) or "-"


def _safe_filename(doc_no: str) -> str:
    cleaned = _SAFE_DOC_NO_RE.sub("_", doc_no.strip())
    return f"{cleaned or 'document'}.pdf"


def _persist_pdf(doc_no: str, pdf_bytes: bytes) -> str:
    """Save generated PDF under `<storage_dir>/generated_pdfs/` and return absolute path."""
    out_dir = get_settings().resolved_storage_dir / "generated_pdfs"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / _safe_filename(doc_no)
    out_path.write_bytes(pdf_bytes)
    return str(out_path)


def _p(text: Any, style: ParagraphStyle) -> Paragraph:
    raw = str(text if text is not None else "-")
    sanitized = _XML_ILLEGAL_CTRL_RE.sub("", raw)
    return Paragraph(escape(sanitized), style)


def _build_styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "brand": ParagraphStyle(
            "TFBrand",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=16,
            leading=19,
            textColor=NAVY,
            spaceAfter=1,
        ),
        "issuer_sub": ParagraphStyle(
            "TFIssuerSub",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11,
            textColor=MUTED_TEXT,
        ),
        "doc_title": ParagraphStyle(
            "TFDocTitle",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=15,
            leading=18,
            alignment=TA_RIGHT,
            textColor=ACCENT_BLUE,
        ),
        "doc_meta_right": ParagraphStyle(
            "TFDocMetaRight",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11.5,
            alignment=TA_RIGHT,
            textColor=SLATE_TEXT,
        ),
        "section_heading": ParagraphStyle(
            "TFSectionHeading",
            parent=base["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=9.5,
            leading=12,
            textColor=NAVY,
            spaceBefore=6,
            spaceAfter=3,
        ),
        "label": ParagraphStyle(
            "TFLabel",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10.5,
            textColor=MUTED_TEXT,
        ),
        "value": ParagraphStyle(
            "TFValue",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11,
            textColor=SLATE_TEXT,
        ),
        "th": ParagraphStyle(
            "TFTh",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10,
            textColor=colors.white,
            alignment=TA_LEFT,
        ),
        "th_right": ParagraphStyle(
            "TFThRight",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10,
            textColor=colors.white,
            alignment=TA_RIGHT,
        ),
        "th_center": ParagraphStyle(
            "TFThCenter",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10,
            textColor=colors.white,
            alignment=TA_CENTER,
        ),
        "td": ParagraphStyle(
            "TFTd",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10.5,
            textColor=SLATE_TEXT,
            alignment=TA_LEFT,
        ),
        "td_right": ParagraphStyle(
            "TFTdRight",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10.5,
            textColor=SLATE_TEXT,
            alignment=TA_RIGHT,
        ),
        "td_center": ParagraphStyle(
            "TFTdCenter",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10.5,
            textColor=SLATE_TEXT,
            alignment=TA_CENTER,
        ),
        "total_label": ParagraphStyle(
            "TFTotalLabel",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9,
            leading=12,
            textColor=NAVY,
            alignment=TA_RIGHT,
        ),
        "total_value": ParagraphStyle(
            "TFTotalValue",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9.5,
            leading=12,
            textColor=NAVY,
            alignment=TA_RIGHT,
        ),
        "note": ParagraphStyle(
            "TFNote",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=11,
            textColor=MUTED_TEXT,
        ),
    }


def _header_flowables(
    styles: dict[str, ParagraphStyle],
    *,
    title: str,
    doc_no: str,
    meta_lines: list[str],
) -> list[Any]:
    left_block = [
        _p(ISSUER_BRAND, styles["brand"]),
        _p(ISSUER_COMPANY, styles["issuer_sub"]),
        _p(ISSUER_LOCATION, styles["issuer_sub"]),
    ]
    right_block = [
        _p(title, styles["doc_title"]),
        _p(f"Document No.: {doc_no}", styles["doc_meta_right"]),
    ] + [_p(line, styles["doc_meta_right"]) for line in meta_lines]

    header_tbl = Table([[left_block, right_block]], colWidths=[90 * mm, 90 * mm])
    header_tbl.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return [
        header_tbl,
        HRFlowable(width="100%", thickness=1.5, color=NAVY, spaceBefore=2, spaceAfter=8),
    ]


def _key_value_grid(
    styles: dict[str, ParagraphStyle],
    rows: list[tuple[str, str, str, str]],
) -> Table:
    data = [
        [
            _p(k1, styles["label"]),
            _p(v1, styles["value"]),
            _p(k2, styles["label"]),
            _p(v2, styles["value"]),
        ]
        for k1, v1, k2, v2 in rows
    ]
    tbl = Table(data, colWidths=[32 * mm, 58 * mm, 34 * mm, 56 * mm])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, BORDER_COLOR),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return tbl


def _signature_block(styles: dict[str, ParagraphStyle]) -> list[Any]:
    sig_tbl = Table(
        [
            [
                _p(
                    f"Issued by {ISSUER_BRAND} / {ISSUER_COMPANY} ({ISSUER_LOCATION})",
                    styles["note"],
                ),
                _p("Authorized Signature", styles["total_label"]),
            ],
            [
                _p("All figures in USD. Generated electronically by TradeFlow AI.", styles["note"]),
                _p("________________________________________", styles["doc_meta_right"]),
            ],
        ],
        colWidths=[105 * mm, 75 * mm],
    )
    sig_tbl.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return [
        Spacer(1, 10 * mm),
        HRFlowable(width="100%", thickness=0.6, color=BORDER_COLOR),
        sig_tbl,
    ]


def _render_pdf(story: list[Any]) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title="TradeFlow AI Trade Document",
        author=f"{ISSUER_BRAND} - {ISSUER_COMPANY}",
    )
    doc.build(story)
    return buf.getvalue()


def generate_srfq_pdf(
    *,
    srfq: SupplierRfq,
    case: RfqCase,
    persist: bool = True,
) -> tuple[bytes, str | None]:
    """Generate English Supplier Request for Quotation (SRFQ) PDF (quantities only, no prices)."""
    styles = _build_styles()
    issue_date = (srfq.created_at or datetime.now(UTC)).date().isoformat()
    due_str = srfq.due_date.isoformat() if srfq.due_date else "As soon as possible"

    story: list[Any] = []
    story.extend(
        _header_flowables(
            styles,
            title="REQUEST FOR QUOTATION (SRFQ)",
            doc_no=srfq.srfq_no,
            meta_lines=[
                f"Case Ref.: {case.case_no}",
                f"Issue Date: {issue_date}",
                f"Due Date: {due_str}",
                "Currency: USD",
            ],
        )
    )

    story.append(_p("Supplier & Inquiry Details", styles["section_heading"]))
    story.append(
        _key_value_grid(
            styles,
            [
                (
                    "Supplier Name",
                    srfq.supplier_name,
                    "Supplier Code",
                    srfq.erp_supplier_code or "-",
                ),
                ("Supplier Email", srfq.supplier_email or "-", "Currency", "USD"),
                ("Incoterms (Ref)", case.incoterms, "Response Due", due_str),
                (
                    "Port of Loading",
                    case.port_of_loading,
                    "Port of Discharge",
                    case.port_of_discharge or "-",
                ),
            ],
        )
    )
    story.append(Spacer(1, 5 * mm))
    story.append(_p("Requested Spare Parts (No Prices Disclosed)", styles["section_heading"]))

    table_data: list[list[Any]] = [
        [
            _p("#", styles["th_center"]),
            _p("Part Number", styles["th"]),
            _p("Description / Specification", styles["th"]),
            _p("Qty", styles["th_right"]),
            _p("Unit", styles["th_center"]),
        ]
    ]
    for idx, item in enumerate(list(srfq.items_snapshot_json or []), start=1):
        table_data.append(
            [
                _p(item.get("line_no", idx), styles["td_center"]),
                _p(item.get("part_number") or "-", styles["td"]),
                _p(item.get("product_name") or item.get("raw_description") or "-", styles["td"]),
                _p(item.get("quantity", ""), styles["td_right"]),
                _p(item.get("unit") or "EA", styles["td_center"]),
            ]
        )

    items_tbl = Table(table_data, colWidths=[12 * mm, 36 * mm, 92 * mm, 20 * mm, 20 * mm])
    items_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, BORDER_COLOR),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(items_tbl)
    story.append(Spacer(1, 5 * mm))
    story.append(
        _p(
            "Please quote unit price (USD), total price (USD), delivery lead time (days), "
            "country of origin per item, and validity date before the response due date.",
            styles["note"],
        )
    )
    story.extend(_signature_block(styles))

    pdf_bytes = _render_pdf(story)
    saved_path = _persist_pdf(srfq.srfq_no, pdf_bytes) if persist else None
    return pdf_bytes, saved_path


def generate_quotation_pdf(
    *,
    quotation: Quotation,
    items: list[QuotationItem],
    case: RfqCase,
    customer: Customer | None,
    persist: bool = True,
) -> tuple[bytes, str | None]:
    """Generate English Customer Quotation PDF with trade metadata and USD totals."""
    styles = _build_styles()
    issue_date = (quotation.created_at or datetime.now(UTC)).date().isoformat()
    customer_name = customer.company_name if customer else (case.raw_customer_name or "-")
    customer_country = customer.country if customer and customer.country else "-"
    customer_contact = customer.contact_name if customer and customer.contact_name else "-"

    story: list[Any] = []
    story.extend(
        _header_flowables(
            styles,
            title="QUOTATION",
            doc_no=quotation.quotation_no,
            meta_lines=[
                f"Version: v{quotation.version} | Case: {case.case_no}",
                f"Issue Date: {issue_date}",
                f"Valid Until: {quotation.valid_until.isoformat()}",
                f"Currency: {quotation.currency}",
            ],
        )
    )

    story.append(_p("Customer & Commercial Terms", styles["section_heading"]))
    story.append(
        _key_value_grid(
            styles,
            [
                ("Customer", customer_name, "Country", customer_country),
                ("Attention", customer_contact, "Payment Terms", quotation.payment_terms),
                ("Incoterms", quotation.incoterms, "Port of Loading", quotation.port_of_loading),
                (
                    "Port of Discharge",
                    quotation.port_of_discharge or "-",
                    "Delivery Lead Time",
                    _format_customer_delivery_terms(quotation.delivery_terms),
                ),
            ],
        )
    )
    story.append(Spacer(1, 5 * mm))
    story.append(_p("Quoted Items (Currency: USD)", styles["section_heading"]))

    table_data: list[list[Any]] = [
        [
            _p("#", styles["th_center"]),
            _p("Part No.", styles["th"]),
            _p("Description", styles["th"]),
            _p("HS Code", styles["th"]),
            _p("Origin", styles["th"]),
            _p("Qty", styles["th_right"]),
            _p("Unit Price (USD)", styles["th_right"]),
            _p("Amount (USD)", styles["th_right"]),
        ]
    ]
    for qi in sorted(items, key=lambda row: row.line_no):
        table_data.append(
            [
                _p(qi.line_no, styles["td_center"]),
                _p(qi.part_number, styles["td"]),
                _p(qi.product_name, styles["td"]),
                _p(qi.hs_code, styles["td"]),
                _p(qi.origin_country, styles["td"]),
                _p(f"{qi.quantity} {qi.unit}", styles["td_right"]),
                _p(_fmt_pdf_money(qi.unit_sell_price), styles["td_right"]),
                _p(_fmt_pdf_money(qi.line_sell), styles["td_right"]),
            ]
        )

    items_tbl = Table(
        table_data,
        colWidths=[8 * mm, 21 * mm, 43 * mm, 20 * mm, 24 * mm, 16 * mm, 24 * mm, 24 * mm],
    )
    items_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, BORDER_COLOR),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(items_tbl)
    story.append(Spacer(1, 4 * mm))

    totals_rows: list[list[Any]] = [
        [
            _p("Subtotal (USD)", styles["total_label"]),
            _p(f"USD {_fmt_pdf_money(quotation.total_sell)}", styles["td_right"]),
        ]
    ]
    if quotation.surcharge_amount > 0 or quotation.requires_manual_surcharge:
        surcharge_desc = (
            f"Surcharge ({quotation.surcharge_note})"
            if quotation.surcharge_note
            else "Freight / Insurance Surcharge (USD)"
        )
        totals_rows.append(
            [
                _p(surcharge_desc, styles["total_label"]),
                _p(f"USD {_fmt_pdf_money(quotation.surcharge_amount)}", styles["td_right"]),
            ]
        )
    totals_rows.append(
        [
            _p("GRAND TOTAL (USD)", styles["total_label"]),
            _p(f"USD {_fmt_pdf_money(quotation.grand_total)}", styles["total_value"]),
        ]
    )

    totals_tbl = Table(totals_rows, colWidths=[132 * mm, 48 * mm])
    totals_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, -1), (-1, -1), LIGHT_BG),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, BORDER_COLOR),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(totals_tbl)
    story.extend(_signature_block(styles))

    pdf_bytes = _render_pdf(story)
    saved_path = _persist_pdf(quotation.quotation_no, pdf_bytes) if persist else None
    return pdf_bytes, saved_path


def generate_purchase_order_pdf(
    *,
    po: PurchaseOrder,
    items: list[PurchaseOrderItem],
    case: RfqCase,
    persist: bool = True,
) -> tuple[bytes, str | None]:
    """Generate English Purchase Order PDF (PROCUREMENT items only)."""
    styles = _build_styles()
    issue_date = (po.created_at or datetime.now(UTC)).date().isoformat()
    expected_str = (
        po.expected_delivery_date.isoformat() if po.expected_delivery_date else "As agreed"
    )

    story: list[Any] = []
    story.extend(
        _header_flowables(
            styles,
            title="PURCHASE ORDER",
            doc_no=po.po_no,
            meta_lines=[
                f"Case Ref.: {case.case_no}",
                f"Issue Date: {issue_date}",
                f"Currency: {po.currency}",
                f"Status: {po.status}",
            ],
        )
    )

    story.append(_p("Supplier & Order Information", styles["section_heading"]))
    story.append(
        _key_value_grid(
            styles,
            [
                ("Supplier Name", po.supplier_name, "Supplier Code", po.erp_supplier_code or "-"),
                (
                    "Expected Delivery",
                    expected_str,
                    "Payment Terms",
                    po.payment_terms or "T/T 30 days",
                ),
                (
                    "Delivery Terms",
                    po.delivery_terms or case.incoterms,
                    "ERP PO No.",
                    po.erp_po_no or "Pending Sync",
                ),
                ("Port of Loading", case.port_of_loading, "Notes", po.notes or "-"),
            ],
        )
    )
    story.append(Spacer(1, 5 * mm))
    story.append(_p("Ordered Procurement Items (Currency: USD)", styles["section_heading"]))

    table_data: list[list[Any]] = [
        [
            _p("#", styles["th_center"]),
            _p("Part Number", styles["th"]),
            _p("Product Name", styles["th"]),
            _p("Qty", styles["th_right"]),
            _p("Unit", styles["th_center"]),
            _p("Unit Cost (USD)", styles["th_right"]),
            _p("Line Total (USD)", styles["th_right"]),
        ]
    ]
    for item in sorted(items, key=lambda row: row.line_no):
        table_data.append(
            [
                _p(item.line_no, styles["td_center"]),
                _p(item.part_number, styles["td"]),
                _p(item.product_name, styles["td"]),
                _p(item.quantity, styles["td_right"]),
                _p(item.unit, styles["td_center"]),
                _p(_fmt_pdf_money(item.unit_cost), styles["td_right"]),
                _p(_fmt_pdf_money(item.line_total), styles["td_right"]),
            ]
        )

    items_tbl = Table(
        table_data,
        colWidths=[10 * mm, 28 * mm, 64 * mm, 16 * mm, 14 * mm, 24 * mm, 24 * mm],
    )
    items_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, BORDER_COLOR),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(items_tbl)
    story.append(Spacer(1, 4 * mm))

    total_tbl = Table(
        [
            [
                _p("TOTAL PURCHASE AMOUNT (USD)", styles["total_label"]),
                _p(f"USD {_fmt_pdf_money(po.total_amount)}", styles["total_value"]),
            ]
        ],
        colWidths=[132 * mm, 48 * mm],
    )
    total_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(total_tbl)
    story.extend(_signature_block(styles))

    pdf_bytes = _render_pdf(story)
    saved_path = _persist_pdf(po.po_no, pdf_bytes) if persist else None
    return pdf_bytes, saved_path


def generate_invoice_pdf(
    *,
    invoice: CommercialInvoice,
    case: RfqCase,
    quotation_no: str,
    customer: Customer | None,
    persist: bool = True,
) -> tuple[bytes, str | None]:
    """Generate English Commercial Invoice PDF with shipment date, HS codes, and origins."""
    styles = _build_styles()
    issue_date = (invoice.issued_at or datetime.now(UTC)).date().isoformat()
    customer_name = customer.company_name if customer else (case.raw_customer_name or "-")
    customer_country = customer.country if customer and customer.country else "-"
    customer_contact = customer.contact_name if customer and customer.contact_name else "-"

    story: list[Any] = []
    story.extend(
        _header_flowables(
            styles,
            title="COMMERCIAL INVOICE",
            doc_no=invoice.invoice_no,
            meta_lines=[
                f"Case Ref.: {case.case_no} | Quotation: {quotation_no}",
                f"Invoice Date: {issue_date}",
                f"Shipment Date: {invoice.shipment_date.isoformat()}",
                f"Currency: {invoice.currency}",
            ],
        )
    )

    story.append(_p("Consignee & Shipping Information", styles["section_heading"]))
    story.append(
        _key_value_grid(
            styles,
            [
                ("Consignee / Buyer", customer_name, "Country", customer_country),
                ("Attention", customer_contact, "Payment Terms", invoice.payment_terms),
                (
                    "Incoterms",
                    invoice.incoterms,
                    "Shipment Date",
                    invoice.shipment_date.isoformat(),
                ),
                (
                    "Port of Loading",
                    invoice.port_of_loading,
                    "Port of Discharge",
                    invoice.port_of_discharge,
                ),
                (
                    "Vessel / Flight",
                    invoice.vessel_or_flight or "-",
                    "Invoice Status",
                    invoice.status,
                ),
            ],
        )
    )
    story.append(Spacer(1, 5 * mm))
    story.append(_p("Invoiced Goods (Currency: USD)", styles["section_heading"]))

    table_data: list[list[Any]] = [
        [
            _p("#", styles["th_center"]),
            _p("Part No.", styles["th"]),
            _p("Description", styles["th"]),
            _p("HS Code", styles["th"]),
            _p("Origin", styles["th"]),
            _p("Qty", styles["th_right"]),
            _p("Unit Price (USD)", styles["th_right"]),
            _p("Amount (USD)", styles["th_right"]),
        ]
    ]
    for idx, item in enumerate(list(invoice.items_snapshot_json or []), start=1):
        unit = str(item.get("unit") or "EA")
        table_data.append(
            [
                _p(item.get("line_no", idx), styles["td_center"]),
                _p(item.get("part_number") or "-", styles["td"]),
                _p(item.get("product_name") or "-", styles["td"]),
                _p(item.get("hs_code") or "-", styles["td"]),
                _p(item.get("origin_country") or "-", styles["td"]),
                _p(f"{item.get('quantity', '')} {unit}", styles["td_right"]),
                _p(_fmt_pdf_money(item.get("unit_sell_price")), styles["td_right"]),
                _p(_fmt_pdf_money(item.get("line_total")), styles["td_right"]),
            ]
        )

    items_tbl = Table(
        table_data,
        colWidths=[8 * mm, 21 * mm, 43 * mm, 20 * mm, 24 * mm, 16 * mm, 24 * mm, 24 * mm],
    )
    items_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, BORDER_COLOR),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(items_tbl)
    story.append(Spacer(1, 4 * mm))

    totals_rows: list[list[Any]] = [
        [
            _p("Subtotal (USD)", styles["total_label"]),
            _p(f"USD {_fmt_pdf_money(invoice.subtotal_amount)}", styles["td_right"]),
        ]
    ]
    if invoice.surcharge_amount > 0:
        totals_rows.append(
            [
                _p("Freight / Insurance Surcharge (USD)", styles["total_label"]),
                _p(f"USD {_fmt_pdf_money(invoice.surcharge_amount)}", styles["td_right"]),
            ]
        )
    totals_rows.append(
        [
            _p("TOTAL INVOICE AMOUNT (USD)", styles["total_label"]),
            _p(f"USD {_fmt_pdf_money(invoice.total_amount)}", styles["total_value"]),
        ]
    )

    totals_tbl = Table(totals_rows, colWidths=[132 * mm, 48 * mm])
    totals_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, -1), (-1, -1), LIGHT_BG),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, BORDER_COLOR),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(totals_tbl)
    story.extend(_signature_block(styles))

    pdf_bytes = _render_pdf(story)
    saved_path = _persist_pdf(invoice.invoice_no, pdf_bytes) if persist else None
    return pdf_bytes, saved_path


def pdf_content_disposition(doc_no: str) -> str:
    """Build safe Content-Disposition attachment header for a PDF download."""
    return f'attachment; filename="{_safe_filename(doc_no)}"'


def read_pdf_if_exists(storage_path: str | None) -> bytes | None:
    """Read an existing persisted PDF inside storage_dir if present."""
    if not storage_path:
        return None
    root = get_settings().resolved_storage_dir.resolve()
    candidate = Path(storage_path).resolve()
    if candidate.is_relative_to(root) and candidate.is_file():
        return candidate.read_bytes()
    return None
