"""Mock ERP Product Master Read endpoints (/erp/v1/products)."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth import verify_erp_api_key
from app.db import get_db
from app.models import ErpProduct
from app.schemas import ProductItem, ProductListResponse, ensure_utc

router = APIRouter(
    prefix="/products",
    tags=["products"],
    dependencies=[Depends(verify_erp_api_key)],
)


def _to_product_item(product: ErpProduct) -> ProductItem:
    return ProductItem(
        id=product.id,
        part_number=product.part_number,
        product_name=product.product_name,
        spec=product.specification,
        category=product.category,
        unit=product.unit,
        manufacturer=product.manufacturer,
        is_active=product.is_active,
        updated_at=ensure_utc(product.updated_at),
    )


@router.get("", response_model=ProductListResponse)
def list_products(
    db: Annotated[Session, Depends(get_db)],
    part_number: Annotated[str | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
    updated_since: Annotated[datetime | None, Query()] = None,
    include_inactive: Annotated[bool, Query()] = False,
) -> ProductListResponse:
    """List ERP product master records with optional exact, search, and delta filters."""
    stmt = select(ErpProduct)

    if not include_inactive:
        stmt = stmt.where(ErpProduct.is_active.is_(True))

    if part_number is not None and part_number.strip():
        stmt = stmt.where(ErpProduct.part_number == part_number.strip())

    if q is not None and q.strip():
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                ErpProduct.part_number.ilike(pattern),
                ErpProduct.product_name.ilike(pattern),
                ErpProduct.manufacturer.ilike(pattern),
            )
        )

    if updated_since is not None:
        cutoff = updated_since
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "sqlite":
            if cutoff.tzinfo is not None:
                cutoff = cutoff.astimezone(UTC).replace(tzinfo=None)
        elif cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=UTC)
        stmt = stmt.where(ErpProduct.updated_at >= cutoff)

    stmt = stmt.order_by(ErpProduct.id.asc())
    products = list(db.scalars(stmt).all())
    items = [_to_product_item(p) for p in products]
    return ProductListResponse(items=items, total=len(items))


@router.get("/{part_number}", response_model=ProductItem)
def get_product(
    part_number: str,
    db: Annotated[Session, Depends(get_db)],
) -> ProductItem:
    """Retrieve a single ERP product master record by exact part_number."""
    product = db.scalar(select(ErpProduct).where(ErpProduct.part_number == part_number))
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "PRODUCT_NOT_FOUND",
                "message": f"Product '{part_number}' was not found in Mock ERP.",
                "details": {"part_number": part_number},
            },
        )
    return _to_product_item(product)
