"""Deterministic English B2B trade email draft generator (no external SMTP sending)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agent import EmailDraft
from app.models.cases import RfqCase, RfqCaseItem
from app.models.master import Customer, ProductCache
from app.models.procurement import SupplierRfq
from app.models.trade_docs import Quotation, QuotationItem
from app.services.pricing_service import format_money

ISSUER_SIGNATURE = (
    "Best regards,\n"
    "Overseas Sales Team\n"
    "TRADEFLOW — Marine Parts Trading Co.\n"
    "Busan, Republic of Korea"
)


def _format_srfq_items_block(items_snapshot: list[dict[str, object]]) -> str:
    lines: list[str] = []
    for idx, item in enumerate(items_snapshot, start=1):
        part_no = str(item.get("part_number") or item.get("raw_part_number") or "-")
        name = str(item.get("product_name") or item.get("raw_description") or "-")
        qty = item.get("quantity", "")
        unit = str(item.get("unit") or "EA")
        lines.append(f"  {idx}. [{part_no}] {name} — Qty: {qty} {unit}")
    return "\n".join(lines) if lines else "  (See attached SRFQ PDF for item specifications.)"


def _format_case_items_block(db: Session, case_id: int) -> str:
    items = list(
        db.execute(
            select(RfqCaseItem)
            .where(RfqCaseItem.case_id == case_id)
            .order_by(RfqCaseItem.line_no.asc())
        ).scalars()
    )
    prod_ids = {i.product_cache_id for i in items if i.product_cache_id is not None}
    prod_map: dict[int, ProductCache] = {}
    if prod_ids:
        for prod in db.execute(
            select(ProductCache).where(ProductCache.id.in_(prod_ids))
        ).scalars():
            prod_map[prod.id] = prod

    lines: list[str] = []
    for item in items:
        prod = prod_map.get(item.product_cache_id) if item.product_cache_id else None
        part_no = prod.part_number if prod else (item.raw_part_number or "-")
        desc = prod.product_name if prod else item.raw_product_name
        lines.append(f"  {item.line_no}. [{part_no}] {desc} — Qty: {item.quantity} {item.unit}")
    return "\n".join(lines) if lines else "  (No line items listed.)"


def create_email_draft(
    db: Session,
    *,
    case: RfqCase,
    draft_type: str,
    srfq: SupplierRfq | None = None,
    quotation: Quotation | None = None,
    recipient_name: str | None = None,
    recipient_email: str | None = None,
    created_by_user_id: int | None = None,
    created_by_agent_run_id: int | None = None,
    notes: str | None = None,
) -> EmailDraft:
    """Build and persist an English B2B email draft for review (never sent automatically)."""
    customer: Customer | None = None
    if case.customer_id is not None:
        customer = db.execute(
            select(Customer).where(Customer.id == case.customer_id)
        ).scalar_one_or_none()

    resolved_recipient_name = recipient_name
    resolved_recipient_email = recipient_email
    subject = ""
    body = ""

    if draft_type == "SUPPLIER_RFQ":
        if srfq is not None:
            resolved_recipient_name = resolved_recipient_name or srfq.supplier_name
            resolved_recipient_email = resolved_recipient_email or srfq.supplier_email
            srfq_ref = srfq.srfq_no
            due_str = srfq.due_date.isoformat() if srfq.due_date else "as soon as possible"
            items_block = _format_srfq_items_block(list(srfq.items_snapshot_json or []))
        else:
            srfq_ref = case.case_no
            due_str = "within 5 business days"
            items_block = _format_case_items_block(db, case.id)

        greeting = resolved_recipient_name or "Sales Team"
        subject = f"[TradeFlow] Request for Quotation — {srfq_ref} ({case.case_no})"
        extra_note = f"\nAdditional Notes: {notes.strip()}\n" if notes and notes.strip() else ""
        body = (
            f"Dear {greeting},\n\n"
            f"We kindly request your best quotation (in USD) for the marine spare parts listed "
            f"below under reference {srfq_ref} (Case: {case.case_no}):\n\n"
            f"{items_block}\n\n"
            f"Reference Incoterms: {case.incoterms}\n"
            f"Requested Response Due Date: {due_str}\n"
            f"{extra_note}\n"
            "Please include your unit prices (USD), delivery lead time (days), country of origin "
            "for each item, and quotation validity period.\n\n"
            f"{ISSUER_SIGNATURE}"
        )
        if srfq is not None:
            srfq.email_subject = subject[:255]
            srfq.email_body_draft = body
            db.add(srfq)

    elif draft_type == "SUPPLIER_REMINDER":
        if srfq is not None:
            resolved_recipient_name = resolved_recipient_name or srfq.supplier_name
            resolved_recipient_email = resolved_recipient_email or srfq.supplier_email
            srfq_ref = srfq.srfq_no
            due_str = srfq.due_date.isoformat() if srfq.due_date else "the requested due date"
            items_block = _format_srfq_items_block(list(srfq.items_snapshot_json or []))
        else:
            srfq_ref = case.case_no
            due_str = "the requested due date"
            items_block = _format_case_items_block(db, case.id)

        greeting = resolved_recipient_name or "Sales Team"
        subject = f"[Reminder] Pending Supplier Quotation — {srfq_ref} ({case.case_no})"
        body = (
            f"Dear {greeting},\n\n"
            f"This is a polite reminder regarding our Request for Quotation {srfq_ref} "
            f"(Case: {case.case_no}), for which the response due date was {due_str}.\n\n"
            f"Requested Items:\n{items_block}\n\n"
            "Could you please share your updated quotation (USD unit price, lead time, and "
            "country of origin) at your earliest convenience so we may proceed with our customer "
            "schedule?\n\n"
            f"{ISSUER_SIGNATURE}"
        )
        if srfq is not None:
            srfq.reminder_draft = body
            db.add(srfq)

    elif draft_type == "CUSTOMER_QUOTATION_REPLY":
        resolved_recipient_name = (
            resolved_recipient_name
            or (customer.contact_name if customer and customer.contact_name else None)
            or (customer.company_name if customer else case.raw_customer_name)
        )
        resolved_recipient_email = resolved_recipient_email or (
            customer.contact_email if customer else None
        )

        if quotation is None:
            quotation = db.execute(
                select(Quotation)
                .where(Quotation.case_id == case.id)
                .order_by(Quotation.version.desc(), Quotation.id.desc())
                .limit(1)
            ).scalar_one_or_none()

        greeting = resolved_recipient_name or "Valued Customer"
        if quotation is not None:
            q_items = list(
                db.execute(
                    select(QuotationItem)
                    .where(QuotationItem.quotation_id == quotation.id)
                    .order_by(QuotationItem.line_no.asc())
                ).scalars()
            )
            item_lines = [
                f"  {qi.line_no}. [{qi.part_number}] {qi.product_name} — "
                f"Qty: {qi.quantity} {qi.unit} | "
                f"Unit Price: USD {format_money(qi.unit_sell_price)} "
                f"| Amount: USD {format_money(qi.line_sell)} "
                f"(HS: {qi.hs_code}, Origin: {qi.origin_country})"
                for qi in q_items
            ]
            items_section = "\n".join(item_lines)
            surcharge_line = (
                f"\nSurcharge ({quotation.surcharge_note or 'Freight & Insurance'}): "
                f"USD {format_money(quotation.surcharge_amount)}"
                if quotation.surcharge_amount > 0
                else ""
            )
            subject = (
                f"[TradeFlow] Formal Quotation {quotation.quotation_no} "
                f"(Case: {case.case_no})"
            )
            body = (
                f"Dear {greeting},\n\n"
                f"Thank you for your inquiry. Please find attached our formal quotation "
                f"{quotation.quotation_no} (Version {quotation.version}) for your review:\n\n"
                f"Quotation Summary:\n"
                f"{items_section}\n\n"
                f"Subtotal: USD {format_money(quotation.total_sell)}"
                f"{surcharge_line}\n"
                f"Grand Total: USD {format_money(quotation.grand_total)}\n\n"
                f"Commercial Terms:\n"
                f"  - Incoterms: {quotation.incoterms}\n"
                f"  - Port of Loading: {quotation.port_of_loading}\n"
                f"  - Port of Discharge: {quotation.port_of_discharge or 'To be confirmed'}\n"
                f"  - Delivery Lead Time: {quotation.delivery_terms or 'As agreed'}\n"
                f"  - Payment Terms: {quotation.payment_terms}\n"
                f"  - Quotation Valid Until: {quotation.valid_until.isoformat()}\n\n"
                "Please let us know if you would like to proceed with your purchase order "
                "or require any further clarification.\n\n"
                f"{ISSUER_SIGNATURE}"
            )
            quotation.email_reply_draft = body
            db.add(quotation)
        else:
            subject = f"[TradeFlow] Quotation Follow-Up — {case.case_no}"
            body = (
                f"Dear {greeting},\n\n"
                f"Thank you for your inquiry under reference {case.case_no}. "
                "We are finalizing our formal quotation and will share the complete offer "
                "shortly.\n\n"
                f"{ISSUER_SIGNATURE}"
            )

    else:  # CLARIFICATION_REQUEST
        resolved_recipient_name = (
            resolved_recipient_name
            or (customer.contact_name if customer and customer.contact_name else None)
            or (customer.company_name if customer else case.raw_customer_name)
        )
        resolved_recipient_email = resolved_recipient_email or (
            customer.contact_email if customer else None
        )
        greeting = resolved_recipient_name or "Valued Partner"
        subject = f"[TradeFlow] Clarification Required — {case.case_no}"
        extra = f"\nDetails: {notes.strip()}\n" if notes and notes.strip() else ""
        body = (
            f"Dear {greeting},\n\n"
            f"Thank you for your inquiry (Reference: {case.case_no}). Before issuing our formal "
            "quotation, could you kindly confirm the part numbers, quantities, and delivery terms "
            f"for the requested items below?\n\n"
            f"{_format_case_items_block(db, case.id)}\n"
            f"{extra}\n"
            "We appreciate your prompt response.\n\n"
            f"{ISSUER_SIGNATURE}"
        )

    draft = EmailDraft(
        case_id=case.id,
        draft_type=draft_type,
        recipient_name=resolved_recipient_name[:200] if resolved_recipient_name else None,
        recipient_email=resolved_recipient_email[:255] if resolved_recipient_email else None,
        subject=subject[:300],
        body=body,
        created_by_agent_run_id=created_by_agent_run_id,
        created_by_user_id=created_by_user_id,
    )
    db.add(draft)
    db.flush()
    return draft
