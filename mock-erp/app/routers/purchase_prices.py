"""Mock ERP Purchase Price History Read endpoints (/erp/v1/purchase-prices)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import verify_erp_api_key
from app.db import get_db
from app.models import ErpProduct, ErpPurchasePriceHistory, ErpSupplier
from app.schemas import PurchasePriceItem, PurchasePriceListResponse, ensure_utc, format_money

router = APIRouter(
    prefix="/purchase-prices",
    tags=["purchase-prices"],
    dependencies=[Depends(verify_erp_api_key)],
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
    items = [
        PurchasePriceItem(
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
        for history, product, supplier in rows
    ]
    return PurchasePriceListResponse(items=items, total=len(items))
