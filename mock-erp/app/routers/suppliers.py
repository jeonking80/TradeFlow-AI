"""Mock ERP Supplier Master Read endpoints (/erp/v1/suppliers)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth import verify_erp_api_key
from app.db import get_db
from app.models import ErpProduct, ErpProductSupplier, ErpSupplier
from app.schemas import SupplierItem, SupplierListResponse, format_money

router = APIRouter(
    prefix="/suppliers",
    tags=["suppliers"],
    dependencies=[Depends(verify_erp_api_key)],
)


@router.get("", response_model=SupplierListResponse)
def list_suppliers(
    db: Annotated[Session, Depends(get_db)],
    part_number: Annotated[str | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
    include_inactive: Annotated[bool, Query()] = False,
) -> SupplierListResponse:
    """List ERP suppliers, optionally filtered by mapped part_number."""
    product_counts_subq = (
        select(
            ErpProductSupplier.supplier_id.label("supplier_id"),
            func.count(ErpProductSupplier.id).label("product_count"),
        )
        .group_by(ErpProductSupplier.supplier_id)
        .subquery()
    )

    if part_number is not None and part_number.strip():
        target_part = part_number.strip()
        stmt = (
            select(
                ErpSupplier,
                ErpProductSupplier,
                func.coalesce(product_counts_subq.c.product_count, 0).label("product_count"),
            )
            .join(ErpProductSupplier, ErpProductSupplier.supplier_id == ErpSupplier.id)
            .join(ErpProduct, ErpProduct.id == ErpProductSupplier.product_id)
            .outerjoin(product_counts_subq, product_counts_subq.c.supplier_id == ErpSupplier.id)
            .where(ErpProduct.part_number == target_part)
        )
        if not include_inactive:
            stmt = stmt.where(ErpSupplier.is_active.is_(True))
        if q is not None and q.strip():
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    ErpSupplier.supplier_code.ilike(pattern),
                    ErpSupplier.supplier_name.ilike(pattern),
                )
            )
        effective_lead_time = func.coalesce(
            ErpProductSupplier.lead_time_days,
            ErpSupplier.default_lead_time_days,
        )
        stmt = stmt.order_by(
            ErpProductSupplier.is_preferred.desc(),
            effective_lead_time.asc(),
            ErpSupplier.id.asc(),
        )
        rows = db.execute(stmt).all()
        items = [
            SupplierItem(
                id=supplier.id,
                supplier_code=supplier.supplier_code,
                supplier_name=supplier.supplier_name,
                country=supplier.country,
                contact_email=supplier.contact_email,
                default_lead_time_days=supplier.default_lead_time_days,
                is_active=supplier.is_active,
                lead_time_days=(
                    mapping.lead_time_days
                    if mapping.lead_time_days is not None
                    else supplier.default_lead_time_days
                ),
                last_quoted_price=format_money(mapping.last_unit_price),
                is_preferred=mapping.is_preferred,
                product_count=int(product_count),
            )
            for supplier, mapping, product_count in rows
        ]
        return SupplierListResponse(items=items, total=len(items))

    stmt_all = select(
        ErpSupplier,
        func.coalesce(product_counts_subq.c.product_count, 0).label("product_count"),
    ).outerjoin(product_counts_subq, product_counts_subq.c.supplier_id == ErpSupplier.id)

    if not include_inactive:
        stmt_all = stmt_all.where(ErpSupplier.is_active.is_(True))
    if q is not None and q.strip():
        pattern = f"%{q.strip()}%"
        stmt_all = stmt_all.where(
            or_(
                ErpSupplier.supplier_code.ilike(pattern),
                ErpSupplier.supplier_name.ilike(pattern),
            )
        )
    stmt_all = stmt_all.order_by(ErpSupplier.id.asc())
    rows_all = db.execute(stmt_all).all()
    items = [
        SupplierItem(
            id=supplier.id,
            supplier_code=supplier.supplier_code,
            supplier_name=supplier.supplier_name,
            country=supplier.country,
            contact_email=supplier.contact_email,
            default_lead_time_days=supplier.default_lead_time_days,
            is_active=supplier.is_active,
            lead_time_days=None,
            last_quoted_price=None,
            is_preferred=None,
            product_count=int(product_count),
        )
        for supplier, product_count in rows_all
    ]
    return SupplierListResponse(items=items, total=len(items))
