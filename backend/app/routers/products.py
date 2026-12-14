"""Product master cache, TradeFlow trade metadata, and ERP proxy router."""

from __future__ import annotations

import math
import re

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, NotFoundError, ValidationError
from app.core.security import get_current_user
from app.db import get_db
from app.models.master import ProductCache, ProductTradeMeta, User
from app.schemas.products import (
    ErpInventoryResponse,
    ErpPurchasePriceResponse,
    ErpSupplierResponse,
    ProductDetailResponse,
    ProductItemResponse,
    ProductListResponse,
    ProductSuppliersResponse,
    ProductTradeMetaResponse,
    ProductTradeMetaUpdateRequest,
)
from app.services.erp_client import ErpClient, get_erp_client

router = APIRouter(prefix="/products", tags=["products"])


def _is_postgresql(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _normalize_part_query(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]", "", value).lower()


def _to_product_item(
    product: ProductCache,
    trade_meta: ProductTradeMeta | None,
) -> ProductItemResponse:
    return ProductItemResponse(
        id=product.id,
        erp_product_id=product.erp_product_id,
        part_number=product.part_number,
        product_name=product.product_name,
        spec=product.specification,
        category=product.category,
        unit=product.unit,
        manufacturer=product.manufacturer,
        is_active=product.is_active,
        erp_synced_at=product.synced_at,
        hs_code=trade_meta.hs_code if trade_meta is not None else None,
        origin_country=trade_meta.origin_country if trade_meta is not None else None,
        trade_meta_notes=trade_meta.notes if trade_meta is not None else None,
    )


def _parse_cached_suppliers(
    raw_suppliers: list[dict[str, object]] | None,
) -> list[ErpSupplierResponse]:
    """Convert cached products_cache.suppliers_json entries into ErpSupplierResponse objects."""
    parsed: list[ErpSupplierResponse] = []
    if not isinstance(raw_suppliers, list):
        return parsed
    for item in raw_suppliers:
        if not isinstance(item, dict):
            continue
        supplier_code = item.get("supplier_code") or item.get("erp_supplier_code")
        supplier_name = item.get("supplier_name")
        if not supplier_code or not supplier_name:
            continue
        last_price = item.get("last_quoted_price")
        if last_price is None:
            last_price = item.get("last_purchase_price")
        supplier_id = (
            item.get("id") if item.get("id") is not None else item.get("erp_supplier_id")
        )
        parsed.append(
            ErpSupplierResponse.model_validate(
                {
                    "id": supplier_id,
                    "supplier_code": str(supplier_code),
                    "erp_supplier_code": str(supplier_code),
                    "supplier_name": str(supplier_name),
                    "country": item.get("country"),
                    "contact_email": item.get("contact_email"),
                    "lead_time_days": item.get("lead_time_days"),
                    "last_quoted_price": last_price,
                    "last_purchase_price": last_price,
                    "is_preferred": item.get("is_preferred"),
                }
            )
        )
    return parsed


@router.get("", response_model=ProductListResponse)
def list_products(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    part_number: str | None = Query(default=None, max_length=100),
    q: str | None = Query(default=None, max_length=200),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProductListResponse:
    """List synchronized products joined with TradeFlow trade metadata and fuzzy search."""
    stmt = select(ProductCache, ProductTradeMeta).outerjoin(
        ProductTradeMeta,
        ProductTradeMeta.product_cache_id == ProductCache.id,
    )

    if part_number is not None and part_number.strip():
        stmt = stmt.where(func.lower(ProductCache.part_number) == part_number.strip().lower())

    q_clean = q.strip() if q else ""
    if q_clean:
        pattern = f"%{q_clean}%"
        norm_q = _normalize_part_query(q_clean)
        if _is_postgresql(db):
            norm_pn = func.regexp_replace(
                func.lower(ProductCache.part_number),
                r"[^a-z0-9]",
                "",
                "g",
            )
            sim_pn = func.similarity(ProductCache.part_number, q_clean)
            sim_name = func.similarity(ProductCache.product_name, q_clean)

            predicates = [
                ProductCache.part_number.ilike(pattern),
                ProductCache.product_name.ilike(pattern),
                ProductCache.manufacturer.ilike(pattern),
                sim_pn >= 0.2,
                sim_name >= 0.2,
            ]
            if norm_q:
                sim_norm = func.similarity(norm_pn, norm_q)
                predicates.append(norm_pn.ilike(f"%{norm_q}%"))
                predicates.append(sim_norm >= 0.25)
                score_expr = func.greatest(sim_norm, sim_pn, sim_name)
            else:
                score_expr = func.greatest(sim_pn, sim_name)

            stmt = stmt.where(or_(*predicates))
            order_clauses = (score_expr.desc(), ProductCache.id.asc())
        else:
            norm_pn = func.replace(
                func.replace(func.lower(ProductCache.part_number), "-", ""),
                " ",
                "",
            )
            predicates = [
                ProductCache.part_number.ilike(pattern),
                ProductCache.product_name.ilike(pattern),
                ProductCache.manufacturer.ilike(pattern),
            ]
            if norm_q:
                predicates.append(norm_pn.like(f"%{norm_q}%"))
                predicates.append(
                    and_(
                        func.length(norm_pn) >= 3,
                        literal(norm_q).like(norm_pn + "%"),
                    )
                )
            stmt = stmt.where(or_(*predicates))
            order_clauses = (ProductCache.id.asc(),)
    else:
        order_clauses = (ProductCache.id.asc(),)

    count_stmt = select(func.count()).select_from(
        stmt.with_only_columns(ProductCache.id).subquery()
    )
    total = int(db.execute(count_stmt).scalar_one())

    offset = (page - 1) * page_size
    rows = db.execute(stmt.order_by(*order_clauses).offset(offset).limit(page_size)).all()
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    return ProductListResponse(
        items=[_to_product_item(product, meta) for product, meta in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{product_id}", response_model=ProductDetailResponse)
def get_product(
    product_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ProductDetailResponse:
    """Retrieve product detail + trade metadata + live Mock ERP inventory & suppliers."""
    row = db.execute(
        select(ProductCache, ProductTradeMeta)
        .outerjoin(ProductTradeMeta, ProductTradeMeta.product_cache_id == ProductCache.id)
        .where(ProductCache.id == product_id)
    ).first()
    if row is None:
        raise NotFoundError(
            f"Product {product_id} was not found.",
            details={"product_id": product_id},
        )

    product, trade_meta = row
    erp_available = True
    realtime_inventory: ErpInventoryResponse | None = None
    registered_suppliers: list[ErpSupplierResponse] = []

    try:
        inv_payload = erp_client.get_product_inventory(product.part_number)
        realtime_inventory = ErpInventoryResponse.model_validate(inv_payload)
    except AppError:
        erp_available = False

    try:
        sup_payload = erp_client.get_suppliers(part_number=product.part_number)
        sup_items = sup_payload.get("items", [])
        if isinstance(sup_items, list):
            registered_suppliers = [ErpSupplierResponse.model_validate(item) for item in sup_items]
    except AppError:
        erp_available = False
        registered_suppliers = _parse_cached_suppliers(product.suppliers_json)

    base = _to_product_item(product, trade_meta)
    return ProductDetailResponse(
        **base.model_dump(),
        product_id=product.id,
        erp_available=erp_available,
        realtime_inventory=realtime_inventory,
        registered_suppliers=registered_suppliers,
    )


@router.patch("/{product_id}/trade-meta", response_model=ProductTradeMetaResponse)
def upsert_product_trade_meta(
    product_id: int,
    payload: ProductTradeMetaUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProductTradeMetaResponse:
    """Create or update TradeFlow-owned trade metadata (hs_code, origin_country, notes)."""
    product = db.execute(
        select(ProductCache).where(ProductCache.id == product_id)
    ).scalar_one_or_none()
    if product is None:
        raise NotFoundError(
            f"Product {product_id} was not found.",
            details={"product_id": product_id},
        )

    trade_meta = db.execute(
        select(ProductTradeMeta).where(ProductTradeMeta.product_cache_id == product.id)
    ).scalar_one_or_none()

    fields_set = payload.model_fields_set
    if trade_meta is None:
        if not payload.hs_code or not payload.origin_country:
            raise ValidationError(
                "Both hs_code and origin_country are required when creating trade metadata.",
                details={"product_id": product_id},
            )
        trade_meta = ProductTradeMeta(
            product_cache_id=product.id,
            hs_code=payload.hs_code,
            origin_country=payload.origin_country,
            notes=payload.notes,
            updated_by=current_user.id,
        )
    else:
        if "hs_code" in fields_set and payload.hs_code is not None:
            trade_meta.hs_code = payload.hs_code
        if "origin_country" in fields_set and payload.origin_country is not None:
            trade_meta.origin_country = payload.origin_country
        if "notes" in fields_set:
            trade_meta.notes = payload.notes
        trade_meta.updated_by = current_user.id

    db.add(trade_meta)
    db.commit()
    db.refresh(trade_meta)

    return ProductTradeMetaResponse(
        id=trade_meta.id,
        product_id=product.id,
        product_cache_id=trade_meta.product_cache_id,
        part_number=product.part_number,
        hs_code=trade_meta.hs_code,
        origin_country=trade_meta.origin_country,
        notes=trade_meta.notes,
        updated_by=trade_meta.updated_by,
        updated_at=trade_meta.updated_at,
    )


@router.get("/{product_id}/inventory", response_model=ErpInventoryResponse)
def get_product_inventory(
    product_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ErpInventoryResponse:
    """Proxy Mock ERP real-time inventory for one product and log INVENTORY_CHECK."""
    product = db.execute(
        select(ProductCache).where(ProductCache.id == product_id)
    ).scalar_one_or_none()
    if product is None:
        raise NotFoundError(
            f"Product {product_id} was not found.",
            details={"product_id": product_id},
        )

    payload = erp_client.fetch_and_log_inventory(
        db,
        product=product,
        triggered_by=current_user.id,
    )
    return ErpInventoryResponse.model_validate(payload)


@router.get("/{product_id}/suppliers", response_model=ProductSuppliersResponse)
def get_product_suppliers(
    product_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    erp_client: ErpClient = Depends(get_erp_client),
) -> ProductSuppliersResponse:
    """Proxy Mock ERP registered suppliers and purchase price history for a product."""
    product = db.execute(
        select(ProductCache).where(ProductCache.id == product_id)
    ).scalar_one_or_none()
    if product is None:
        raise NotFoundError(
            f"Product {product_id} was not found.",
            details={"product_id": product_id},
        )

    suppliers_payload = erp_client.get_suppliers(part_number=product.part_number)
    prices_payload = erp_client.get_purchase_prices(part_number=product.part_number)

    suppliers = [
        ErpSupplierResponse.model_validate(item) for item in suppliers_payload.get("items", [])
    ]
    purchase_prices = [
        ErpPurchasePriceResponse.model_validate(item) for item in prices_payload.get("items", [])
    ]
    return ProductSuppliersResponse(
        product_id=product.id,
        part_number=product.part_number,
        suppliers=suppliers,
        purchase_prices=purchase_prices,
    )
