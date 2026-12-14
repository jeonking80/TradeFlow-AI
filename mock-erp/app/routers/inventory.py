"""Mock ERP Inventory Read endpoints (/erp/v1/inventory)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import verify_erp_api_key
from app.db import get_db
from app.models import ErpInventory, ErpProduct
from app.schemas import InventoryItem, InventoryListResponse, ensure_utc, format_money

router = APIRouter(
    prefix="/inventory",
    tags=["inventory"],
    dependencies=[Depends(verify_erp_api_key)],
)


def _to_inventory_item(product: ErpProduct, inventory: ErpInventory | None) -> InventoryItem:
    if inventory is None:
        return InventoryItem(
            product_id=product.id,
            part_number=product.part_number,
            on_hand_qty=0,
            reserved_qty=0,
            available_qty=0,
            avg_purchase_price=None,
            updated_at=ensure_utc(product.updated_at),
        )
    return InventoryItem(
        product_id=product.id,
        part_number=product.part_number,
        on_hand_qty=inventory.on_hand_qty,
        reserved_qty=inventory.reserved_qty,
        available_qty=inventory.available_qty,
        avg_purchase_price=format_money(inventory.avg_purchase_price),
        updated_at=ensure_utc(inventory.updated_at),
    )


@router.get("", response_model=InventoryListResponse)
def list_inventory(
    db: Annotated[Session, Depends(get_db)],
    part_numbers: Annotated[str | None, Query()] = None,
) -> InventoryListResponse:
    """Batch query ERP available inventory by comma-separated part_numbers or all active products."""
    stmt = select(ErpProduct, ErpInventory).outerjoin(
        ErpInventory, ErpInventory.product_id == ErpProduct.id
    )

    if part_numbers is not None and part_numbers.strip():
        requested = [pn.strip() for pn in part_numbers.split(",") if pn.strip()]
        if not requested:
            return InventoryListResponse(items=[])
        stmt = stmt.where(ErpProduct.part_number.in_(requested))
    else:
        stmt = stmt.where(ErpProduct.is_active.is_(True))

    stmt = stmt.order_by(ErpProduct.id.asc())
    rows = db.execute(stmt).all()
    items = [_to_inventory_item(product, inventory) for product, inventory in rows]
    return InventoryListResponse(items=items)


@router.get("/{part_number}", response_model=InventoryItem)
def get_inventory(
    part_number: str,
    db: Annotated[Session, Depends(get_db)],
) -> InventoryItem:
    """Retrieve real-time ERP inventory and average purchase price for a single part_number."""
    row = db.execute(
        select(ErpProduct, ErpInventory)
        .outerjoin(ErpInventory, ErpInventory.product_id == ErpProduct.id)
        .where(ErpProduct.part_number == part_number)
    ).first()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "PRODUCT_NOT_FOUND",
                "message": f"Product '{part_number}' was not found in Mock ERP.",
                "details": {"part_number": part_number},
            },
        )
    product, inventory = row
    return _to_inventory_item(product, inventory)
