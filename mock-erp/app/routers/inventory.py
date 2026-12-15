"""Mock ERP Inventory Read/Write endpoints (/erp/v1/inventory)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import verify_erp_api_key
from app.config import Settings, get_settings
from app.db import get_db
from app.models import ErpInventory, ErpProduct
from app.routers.admin import maybe_trigger_simulated_fault
from app.schemas import (
    InventoryItem,
    InventoryListResponse,
    InventoryReserveRequest,
    InventoryReserveResponse,
    ensure_utc,
    format_money,
)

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
    available_qty = int(inventory.on_hand_qty) - int(inventory.reserved_qty)
    return InventoryItem(
        product_id=product.id,
        part_number=product.part_number,
        on_hand_qty=inventory.on_hand_qty,
        reserved_qty=inventory.reserved_qty,
        available_qty=available_qty,
        avg_purchase_price=format_money(inventory.avg_purchase_price),
        updated_at=ensure_utc(inventory.updated_at),
    )


def _aggregate_requested_quantities(payload: InventoryReserveRequest) -> list[tuple[str, int]]:
    totals: dict[str, int] = {}
    for entry in payload.items:
        pn = entry.part_number.strip()
        totals[pn] = totals.get(pn, 0) + int(entry.quantity)
    # Deterministic sorted order prevents row-lock deadlocks under concurrent reservations.
    return sorted(totals.items(), key=lambda pair: pair[0])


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


@router.post("/reserve", response_model=InventoryReserveResponse)
def reserve_inventory(
    payload: InventoryReserveRequest,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    x_erp_simulate_failure: Annotated[
        str | None,
        Header(alias="X-ERP-Simulate-Failure"),
    ] = None,
) -> InventoryReserveResponse:
    """Atomically reserve inventory quantities (FOR UPDATE on PostgreSQL; 409 if insufficient)."""
    maybe_trigger_simulated_fault(
        "POST /erp/v1/inventory/reserve",
        simulate_header=x_erp_simulate_failure,
        settings=settings,
    )
    aggregated = _aggregate_requested_quantities(payload)
    use_for_update = db.get_bind().dialect.name == "postgresql"

    locked_entries: list[tuple[ErpProduct, ErpInventory, int]] = []
    for part_number, qty in aggregated:
        product = db.execute(
            select(ErpProduct).where(ErpProduct.part_number == part_number)
        ).scalar_one_or_none()
        if product is None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "PRODUCT_NOT_FOUND",
                    "message": f"Product '{part_number}' was not found in Mock ERP.",
                    "details": {"part_number": part_number},
                },
            )

        inv_stmt = select(ErpInventory).where(ErpInventory.product_id == product.id)
        if use_for_update:
            inv_stmt = inv_stmt.with_for_update()
        inventory = db.execute(inv_stmt).scalar_one_or_none()
        available_qty = (
            int(inventory.on_hand_qty) - int(inventory.reserved_qty)
            if inventory is not None
            else 0
        )
        if inventory is None or available_qty < qty:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "INSUFFICIENT_INVENTORY",
                    "message": (
                        f"Insufficient available inventory for '{part_number}': "
                        f"requested {qty}, available {available_qty}."
                    ),
                    "details": {
                        "part_number": part_number,
                        "requested_qty": qty,
                        "available_qty": available_qty,
                    },
                },
            )
        locked_entries.append((product, inventory, qty))

    for _, inventory, qty in locked_entries:
        inventory.reserved_qty = int(inventory.reserved_qty) + qty
        db.add(inventory)

    db.commit()

    updated_items: list[InventoryItem] = []
    for product, inventory, _ in locked_entries:
        db.refresh(inventory)
        updated_items.append(_to_inventory_item(product, inventory))

    return InventoryReserveResponse(items=updated_items)


@router.post("/release", response_model=InventoryReserveResponse)
def release_inventory(
    payload: InventoryReserveRequest,
    db: Annotated[Session, Depends(get_db)],
) -> InventoryReserveResponse:
    """Safely release previously reserved inventory (clamped at reserved_qty >= 0)."""
    aggregated = _aggregate_requested_quantities(payload)
    use_for_update = db.get_bind().dialect.name == "postgresql"

    locked_entries: list[tuple[ErpProduct, ErpInventory | None, int]] = []
    for part_number, qty in aggregated:
        product = db.execute(
            select(ErpProduct).where(ErpProduct.part_number == part_number)
        ).scalar_one_or_none()
        if product is None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "PRODUCT_NOT_FOUND",
                    "message": f"Product '{part_number}' was not found in Mock ERP.",
                    "details": {"part_number": part_number},
                },
            )

        inv_stmt = select(ErpInventory).where(ErpInventory.product_id == product.id)
        if use_for_update:
            inv_stmt = inv_stmt.with_for_update()
        inventory = db.execute(inv_stmt).scalar_one_or_none()
        locked_entries.append((product, inventory, qty))

    for _, inventory, qty in locked_entries:
        if inventory is not None:
            inventory.reserved_qty = max(0, int(inventory.reserved_qty) - qty)
            db.add(inventory)

    db.commit()

    updated_items: list[InventoryItem] = []
    for product, inventory, _ in locked_entries:
        if inventory is not None:
            db.refresh(inventory)
        updated_items.append(_to_inventory_item(product, inventory))

    return InventoryReserveResponse(items=updated_items)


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
