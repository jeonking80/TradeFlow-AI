"""Mock ERP Inventory Read/Write endpoints (/erp/v1/inventory)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import verify_erp_api_key
from app.config import Settings, get_settings
from app.db import get_db
from app.models import ErpInventory, ErpInventoryReservation, ErpProduct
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


def _parse_optional_idempotency_uuid(raw_header: str | None) -> str | None:
    """Validate optional Idempotency-Key header as canonical hyphenated RFC 4122 UUID."""
    if raw_header is None:
        return None
    candidate = raw_header.strip()
    if not candidate:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "INVALID_IDEMPOTENCY_KEY",
                "message": "Idempotency-Key header must be a valid RFC 4122 UUID.",
                "details": {"idempotency_key": raw_header},
            },
        )
    try:
        parsed = uuid.UUID(candidate)
    except (ValueError, AttributeError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "INVALID_IDEMPOTENCY_KEY",
                "message": "Idempotency-Key header must be a valid RFC 4122 UUID.",
                "details": {"idempotency_key": candidate},
            },
        ) from exc

    if (
        str(parsed) != candidate.lower()
        or parsed.variant != uuid.RFC_4122
        or parsed.version not in (1, 3, 4, 5)
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "INVALID_IDEMPOTENCY_KEY",
                "message": "Idempotency-Key header must be a canonical hyphenated RFC 4122 UUID.",
                "details": {"idempotency_key": candidate},
            },
        )
    return str(parsed)


def _canonicalize_reservation_items(aggregated: list[tuple[str, int]]) -> tuple[str, str]:
    """Serialize canonical sorted (part_number, quantity) items and compute SHA-256 digest."""
    canonical_items = [{"part_number": pn, "quantity": qty} for pn, qty in aggregated]
    items_json = json.dumps(canonical_items, sort_keys=True, separators=(",", ":"))
    request_hash = hashlib.sha256(items_json.encode("utf-8")).hexdigest()
    return items_json, request_hash


def _load_inventory_items_for_parts(db: Session, part_numbers: list[str]) -> list[InventoryItem]:
    if not part_numbers:
        return []
    rows = db.execute(
        select(ErpProduct, ErpInventory)
        .outerjoin(ErpInventory, ErpInventory.product_id == ErpProduct.id)
        .where(ErpProduct.part_number.in_(part_numbers))
        .order_by(ErpProduct.part_number.asc())
    ).all()
    by_pn = {product.part_number: _to_inventory_item(product, inventory) for product, inventory in rows}
    return [by_pn[pn] for pn in sorted(set(part_numbers)) if pn in by_pn]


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
    idempotency_key_header: Annotated[
        str | None,
        Header(alias="Idempotency-Key"),
    ] = None,
    x_erp_simulate_failure: Annotated[
        str | None,
        Header(alias="X-ERP-Simulate-Failure"),
    ] = None,
) -> InventoryReserveResponse:
    """Atomically reserve inventory quantities (FOR UPDATE on PG; idempotent via Idempotency-Key)."""
    maybe_trigger_simulated_fault(
        "POST /erp/v1/inventory/reserve",
        simulate_header=x_erp_simulate_failure,
        settings=settings,
    )
    idempotency_key = _parse_optional_idempotency_uuid(idempotency_key_header)
    aggregated = _aggregate_requested_quantities(payload)
    items_json, request_hash = _canonicalize_reservation_items(aggregated)
    part_numbers = [pn for pn, _ in aggregated]
    use_for_update = db.get_bind().dialect.name == "postgresql"

    if idempotency_key is not None:
        existing = db.execute(
            select(ErpInventoryReservation).where(
                ErpInventoryReservation.idempotency_key == idempotency_key
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.request_hash != request_hash:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "IDEMPOTENCY_KEY_CONFLICT",
                        "message": (
                            "Idempotency-Key was already used with a different reservation payload."
                        ),
                        "details": {"idempotency_key": idempotency_key},
                    },
                )
            if existing.status == "RELEASED":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "RESERVATION_ALREADY_RELEASED",
                        "message": (
                            "Inventory reservation for this Idempotency-Key has already been "
                            "released."
                        ),
                        "details": {"idempotency_key": idempotency_key},
                    },
                )
            return InventoryReserveResponse(
                items=_load_inventory_items_for_parts(db, part_numbers),
                replayed=True,
            )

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

    if idempotency_key is not None:
        db.add(
            ErpInventoryReservation(
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                items_json=items_json,
                status="RESERVED",
            )
        )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if idempotency_key is not None:
            raced = db.execute(
                select(ErpInventoryReservation).where(
                    ErpInventoryReservation.idempotency_key == idempotency_key
                )
            ).scalar_one_or_none()
            if raced is not None:
                if raced.request_hash != request_hash:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "code": "IDEMPOTENCY_KEY_CONFLICT",
                            "message": (
                                "Idempotency-Key was already used with a different reservation payload."
                            ),
                            "details": {"idempotency_key": idempotency_key},
                        },
                    ) from exc
                if raced.status == "RELEASED":
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "code": "RESERVATION_ALREADY_RELEASED",
                            "message": (
                                "Inventory reservation for this Idempotency-Key has already been "
                                "released."
                            ),
                            "details": {"idempotency_key": idempotency_key},
                        },
                    ) from exc
                return InventoryReserveResponse(
                    items=_load_inventory_items_for_parts(db, part_numbers),
                    replayed=True,
                )
        raise

    updated_items: list[InventoryItem] = []
    for product, inventory, _ in locked_entries:
        db.refresh(inventory)
        updated_items.append(_to_inventory_item(product, inventory))

    return InventoryReserveResponse(items=updated_items, replayed=False)


@router.post("/release", response_model=InventoryReserveResponse)
def release_inventory(
    payload: InventoryReserveRequest,
    db: Annotated[Session, Depends(get_db)],
    idempotency_key_header: Annotated[
        str | None,
        Header(alias="Idempotency-Key"),
    ] = None,
) -> InventoryReserveResponse:
    """Safely release previously reserved inventory (scoped & idempotent when Idempotency-Key set)."""
    idempotency_key = _parse_optional_idempotency_uuid(idempotency_key_header)
    aggregated = _aggregate_requested_quantities(payload)
    use_for_update = db.get_bind().dialect.name == "postgresql"

    if idempotency_key is not None:
        res_stmt = select(ErpInventoryReservation).where(
            ErpInventoryReservation.idempotency_key == idempotency_key
        )
        if use_for_update:
            res_stmt = res_stmt.with_for_update()
        existing = db.execute(res_stmt).scalar_one_or_none()

        if existing is None:
            # Reservation key was never recorded -> do not touch other cases' reservations.
            return InventoryReserveResponse(
                items=_load_inventory_items_for_parts(db, [pn for pn, _ in aggregated]),
                replayed=False,
            )

        recorded_raw = json.loads(existing.items_json)
        recorded_pairs: list[tuple[str, int]] = sorted(
            [
                (str(entry["part_number"]).strip(), int(entry["quantity"]))
                for entry in recorded_raw
                if isinstance(entry, dict)
            ],
            key=lambda pair: pair[0],
        )
        recorded_parts = [pn for pn, _ in recorded_pairs]

        if existing.status == "RELEASED":
            return InventoryReserveResponse(
                items=_load_inventory_items_for_parts(db, recorded_parts),
                replayed=True,
            )

        locked_scoped: list[tuple[ErpProduct, ErpInventory | None, int]] = []
        for part_number, qty in recorded_pairs:
            product = db.execute(
                select(ErpProduct).where(ErpProduct.part_number == part_number)
            ).scalar_one_or_none()
            if product is None:
                continue
            inv_stmt = select(ErpInventory).where(ErpInventory.product_id == product.id)
            if use_for_update:
                inv_stmt = inv_stmt.with_for_update()
            inventory = db.execute(inv_stmt).scalar_one_or_none()
            locked_scoped.append((product, inventory, qty))

        for _, inventory, qty in locked_scoped:
            if inventory is not None:
                inventory.reserved_qty = max(0, int(inventory.reserved_qty) - qty)
                db.add(inventory)

        existing.status = "RELEASED"
        existing.released_at = datetime.now(UTC)
        db.add(existing)
        db.commit()

        scoped_items: list[InventoryItem] = []
        for product, inventory, _ in locked_scoped:
            if inventory is not None:
                db.refresh(inventory)
            scoped_items.append(_to_inventory_item(product, inventory))
        return InventoryReserveResponse(items=scoped_items, replayed=False)

    # Legacy unscoped release path when Idempotency-Key is omitted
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

    return InventoryReserveResponse(items=updated_items, replayed=False)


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
