"""Mock ERP Purchase Price History Read/Write endpoints (/erp/v1/purchase-prices)."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import verify_erp_api_key
from app.db import get_db
from app.models import (
    ErpProduct,
    ErpProductSupplier,
    ErpPurchaseOrder,
    ErpPurchasePriceHistory,
    ErpSupplier,
)
from app.schemas import (
    PurchasePriceCreateRequest,
    PurchasePriceItem,
    PurchasePriceListResponse,
    ensure_utc,
    format_money,
    quantize_money,
)

router = APIRouter(
    prefix="/purchase-prices",
    tags=["purchase-prices"],
    dependencies=[Depends(verify_erp_api_key)],
)


def _to_price_item(
    history: ErpPurchasePriceHistory,
    product: ErpProduct,
    supplier: ErpSupplier,
) -> PurchasePriceItem:
    return PurchasePriceItem(
        id=history.id,
        product_id=history.product_id,
        part_number=product.part_number,
        supplier_id=history.supplier_id,
        supplier_code=supplier.supplier_code,
        supplier_name=supplier.supplier_name,
        unit_price=format_money(history.unit_price) or "0.00",
        currency=history.currency.strip(),
        effective_date=history.effective_date,
        source_po_id=history.source_po_id,
        created_at=ensure_utc(history.created_at),
    )


@router.get("", response_model=PurchasePriceListResponse)
def list_purchase_prices(
    db: Annotated[Session, Depends(get_db)],
    part_number: Annotated[str | None, Query()] = None,
    supplier_code: Annotated[str | None, Query()] = None,
    erp_supplier_code: Annotated[str | None, Query()] = None,
) -> PurchasePriceListResponse:
    """List historical ERP purchase prices ordered by effective_date DESC, id DESC."""
    stmt = (
        select(ErpPurchasePriceHistory, ErpProduct, ErpSupplier)
        .join(ErpProduct, ErpProduct.id == ErpPurchasePriceHistory.product_id)
        .join(ErpSupplier, ErpSupplier.id == ErpPurchasePriceHistory.supplier_id)
    )

    if part_number is not None and part_number.strip():
        stmt = stmt.where(ErpProduct.part_number == part_number.strip())

    effective_supplier_code = (
        supplier_code.strip()
        if supplier_code and supplier_code.strip()
        else (erp_supplier_code.strip() if erp_supplier_code and erp_supplier_code.strip() else None)
    )
    if effective_supplier_code:
        stmt = stmt.where(ErpSupplier.supplier_code == effective_supplier_code)

    stmt = stmt.order_by(
        ErpPurchasePriceHistory.effective_date.desc(),
        ErpPurchasePriceHistory.id.desc(),
    )
    rows = db.execute(stmt).all()
    items = [_to_price_item(history, product, supplier) for history, product, supplier in rows]
    return PurchasePriceListResponse(items=items, total=len(items))


@router.post("", response_model=PurchasePriceItem, status_code=status.HTTP_201_CREATED)
def record_purchase_price(
    payload: PurchasePriceCreateRequest,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> PurchasePriceItem:
    """Record a supplier purchase price idempotently by PO source and upsert supplier mapping."""
    part_number = payload.part_number.strip()
    supplier_code = payload.erp_supplier_code.strip()

    product = db.execute(
        select(ErpProduct).where(ErpProduct.part_number == part_number)
    ).scalar_one_or_none()
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "PRODUCT_NOT_FOUND",
                "message": f"Product '{part_number}' was not found in Mock ERP.",
                "details": {"part_number": part_number},
            },
        )

    supplier = db.execute(
        select(ErpSupplier).where(ErpSupplier.supplier_code == supplier_code)
    ).scalar_one_or_none()
    if supplier is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "SUPPLIER_NOT_FOUND",
                "message": f"Supplier '{supplier_code}' was not found in Mock ERP.",
                "details": {"erp_supplier_code": supplier_code},
            },
        )

    source_po_id: int | None = None
    if payload.source_erp_po_no is not None and payload.source_erp_po_no.strip():
        po_no = payload.source_erp_po_no.strip()
        po = db.execute(
            select(ErpPurchaseOrder).where(ErpPurchaseOrder.erp_po_no == po_no)
        ).scalar_one_or_none()
        if po is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "PO_NOT_FOUND",
                    "message": f"ERP purchase order '{po_no}' was not found.",
                    "details": {"source_erp_po_no": po_no},
                },
            )
        source_po_id = po.id

    unit_price_q2 = quantize_money(payload.unit_price)

    if source_po_id is not None:
        existing = db.execute(
            select(ErpPurchasePriceHistory)
            .where(
                ErpPurchasePriceHistory.product_id == product.id,
                ErpPurchasePriceHistory.supplier_id == supplier.id,
                ErpPurchasePriceHistory.source_po_id == source_po_id,
                ErpPurchasePriceHistory.unit_price == unit_price_q2,
            )
            .order_by(ErpPurchasePriceHistory.id.asc())
            .limit(1)
        ).scalar_one_or_none()
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            return _to_price_item(existing, product, supplier)

    history = ErpPurchasePriceHistory(
        product_id=product.id,
        supplier_id=supplier.id,
        unit_price=unit_price_q2,
        currency=payload.currency,
        source_po_id=source_po_id,
        effective_date=payload.effective_date or date.today(),
    )
    db.add(history)

    mapping = db.execute(
        select(ErpProductSupplier).where(
            ErpProductSupplier.product_id == product.id,
            ErpProductSupplier.supplier_id == supplier.id,
        )
    ).scalar_one_or_none()
    if mapping is not None:
        mapping.last_unit_price = unit_price_q2
        db.add(mapping)
    else:
        db.add(
            ErpProductSupplier(
                product_id=product.id,
                supplier_id=supplier.id,
                last_unit_price=unit_price_q2,
                currency=payload.currency,
                lead_time_days=supplier.default_lead_time_days,
                is_preferred=False,
            )
        )

    db.commit()
    db.refresh(history)
    response.status_code = status.HTTP_201_CREATED
    return _to_price_item(history, product, supplier)
