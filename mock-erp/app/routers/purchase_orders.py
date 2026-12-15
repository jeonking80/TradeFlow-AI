"""Mock ERP Purchase Order Write/Read endpoints with RFC 4122 UUID idempotency."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import verify_erp_api_key
from app.config import Settings, get_settings
from app.db import get_db
from app.models import (
    ErpProduct,
    ErpProductSupplier,
    ErpPurchaseOrder,
    ErpPurchasePriceHistory,
    ErpSupplier,
)
from app.routers.admin import maybe_trigger_simulated_fault
from app.schemas import (
    ErpPurchaseOrderCreateRequest,
    ErpPurchaseOrderDetailItem,
    ErpPurchaseOrderDetailResponse,
    ErpPurchaseOrderListResponse,
    ErpPurchaseOrderRegisterResponse,
    ensure_utc,
    format_money,
    quantize_money,
)

router = APIRouter(
    prefix="/purchase-orders",
    tags=["purchase-orders"],
    dependencies=[Depends(verify_erp_api_key)],
)


def _parse_rfc4122_uuid(raw_header: str | None) -> uuid.UUID:
    """Strictly validate Idempotency-Key as canonical hyphenated RFC 4122 UUID."""
    if raw_header is None or not raw_header.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "INVALID_UUID",
                "message": "Idempotency-Key header is required and must be an RFC 4122 UUID.",
            },
        )
    candidate = raw_header.strip()
    try:
        parsed = uuid.UUID(candidate)
    except (ValueError, AttributeError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "INVALID_UUID",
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
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "INVALID_UUID",
                "message": "Idempotency-Key header must be a canonical hyphenated RFC 4122 UUID.",
                "details": {"idempotency_key": candidate},
            },
        )
    return parsed


def _compute_request_payload_hash(payload: ErpPurchaseOrderCreateRequest) -> str:
    """Compute canonical SHA-256 payload digest for idempotency conflict detection."""
    normalized_items = sorted(
        [
            {
                "part_number": item.part_number.strip(),
                "quantity": int(item.quantity),
                "unit_cost": format_money(item.unit_cost) or "0.00",
            }
            for item in payload.items
        ],
        key=lambda row: (str(row["part_number"]), int(row["quantity"]), str(row["unit_cost"])),
    )
    canonical = {
        "currency": payload.currency,
        "erp_supplier_code": payload.erp_supplier_code.strip(),
        "expected_delivery_date": (
            payload.expected_delivery_date.isoformat()
            if payload.expected_delivery_date is not None
            else None
        ),
        "external_po_no": payload.external_po_no.strip(),
        "items": normalized_items,
        "total_amount": format_money(payload.total_amount) or "0.00",
    }
    serialized = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _generate_erp_po_no(db: Session) -> str:
    """Generate sequential ERP-PO-YYYY-NNNN identifier using PostgreSQL sequence or SQLite count."""
    year = datetime.now(UTC).year
    bind = db.get_bind()
    if bind.dialect.name == "postgresql":
        seq_val = int(db.execute(text("SELECT nextval('seq_erp_po_no')")).scalar_one())
    else:
        max_id = db.execute(select(func.coalesce(func.max(ErpPurchaseOrder.id), 0))).scalar_one()
        seq_val = int(max_id) + 1
    return f"ERP-PO-{year}-{seq_val:04d}"


def _serialize_po_detail(
    po: ErpPurchaseOrder,
    supplier: ErpSupplier,
) -> ErpPurchaseOrderDetailResponse:
    raw_items = list(po.items_json or [])
    items = [
        ErpPurchaseOrderDetailItem(
            part_number=str(entry.get("part_number", "")),
            quantity=int(entry.get("quantity", 0)),
            unit_cost=format_money(Decimal(str(entry.get("unit_cost", "0.00")))) or "0.00",
        )
        for entry in raw_items
        if isinstance(entry, dict)
    ]
    return ErpPurchaseOrderDetailResponse(
        id=po.id,
        erp_po_no=po.erp_po_no,
        external_po_no=po.external_po_no,
        idempotency_key=str(po.idempotency_key),
        erp_supplier_code=supplier.supplier_code,
        supplier_name=supplier.supplier_name,
        currency=po.currency.strip(),
        total_amount=format_money(po.total_amount) or "0.00",
        expected_delivery_date=po.expected_delivery_date,
        status=po.status,
        items=items,
        registered_at=ensure_utc(po.created_at),
        updated_at=ensure_utc(po.updated_at),
    )


@router.post("", response_model=ErpPurchaseOrderRegisterResponse)
def register_purchase_order(
    payload: ErpPurchaseOrderCreateRequest,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    idempotency_key_header: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    x_erp_simulate_failure: Annotated[
        str | None,
        Header(alias="X-ERP-Simulate-Failure"),
    ] = None,
) -> ErpPurchaseOrderRegisterResponse:
    """Register a purchase order idempotently using an RFC 4122 UUID Idempotency-Key."""
    # 1. Trigger simulated fault BEFORE any DB write so failed attempts leave 0 rows.
    maybe_trigger_simulated_fault(
        "POST /erp/v1/purchase-orders",
        x_erp_simulate_failure,
        settings=settings,
    )

    # 2. Strictly validate RFC 4122 UUID Idempotency-Key header.
    idem_uuid = _parse_rfc4122_uuid(idempotency_key_header)

    # 3. Compute canonical SHA-256 request payload digest.
    payload_hash = _compute_request_payload_hash(payload)

    # 4. Check for existing PO by idempotency_key.
    existing = db.execute(
        select(ErpPurchaseOrder).where(ErpPurchaseOrder.idempotency_key == idem_uuid)
    ).scalar_one_or_none()
    if existing is not None:
        if existing.request_payload_hash == payload_hash:
            response.status_code = status.HTTP_200_OK
            return ErpPurchaseOrderRegisterResponse(
                erp_po_id=existing.id,
                erp_po_no=existing.erp_po_no,
                external_po_no=existing.external_po_no,
                idempotency_key=str(existing.idempotency_key),
                status=existing.status,
                idempotent_replay=True,
                registered_at=ensure_utc(existing.created_at),
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "IDEMPOTENCY_KEY_CONFLICT",
                "message": "Idempotency-Key was already used with a different request payload.",
                "details": {"idempotency_key": str(idem_uuid)},
            },
        )

    # 4b. Reject duplicate external_po_no under a different idempotency_key.
    external_po_no = payload.external_po_no.strip()
    existing_ext = db.execute(
        select(ErpPurchaseOrder).where(ErpPurchaseOrder.external_po_no == external_po_no)
    ).scalar_one_or_none()
    if existing_ext is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "DUPLICATE_EXTERNAL_PO_NO",
                "message": (
                    f"External PO '{external_po_no}' is already registered under a different "
                    "idempotency key."
                ),
                "details": {
                    "external_po_no": external_po_no,
                    "existing_erp_po_no": existing_ext.erp_po_no,
                },
            },
        )

    # 5. Validate supplier and all products exist.
    supplier_code = payload.erp_supplier_code.strip()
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

    part_numbers = [item.part_number.strip() for item in payload.items]
    products = list(
        db.execute(
            select(ErpProduct).where(ErpProduct.part_number.in_(set(part_numbers)))
        ).scalars()
    )
    products_by_pn = {prod.part_number: prod for prod in products}
    for pn in part_numbers:
        if pn not in products_by_pn:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "PRODUCT_NOT_FOUND",
                    "message": f"Product '{pn}' was not found in Mock ERP.",
                    "details": {"part_number": pn},
                },
            )

    # 6. Insert ErpPurchaseOrder + ErpPurchasePriceHistory + upsert ErpProductSupplier.
    erp_po_no = _generate_erp_po_no(db)
    stored_items_json: list[dict[str, object]] = [
        {
            "part_number": item.part_number.strip(),
            "quantity": int(item.quantity),
            "unit_cost": format_money(item.unit_cost) or "0.00",
        }
        for item in payload.items
    ]
    po = ErpPurchaseOrder(
        erp_po_no=erp_po_no,
        external_po_no=external_po_no,
        idempotency_key=idem_uuid,
        request_payload_hash=payload_hash,
        supplier_id=supplier.id,
        currency=payload.currency,
        total_amount=quantize_money(payload.total_amount),
        expected_delivery_date=payload.expected_delivery_date,
        items_json=stored_items_json,
        status="REGISTERED",
    )
    db.add(po)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raced = db.execute(
            select(ErpPurchaseOrder).where(ErpPurchaseOrder.idempotency_key == idem_uuid)
        ).scalar_one_or_none()
        if raced is not None:
            if raced.request_payload_hash == payload_hash:
                response.status_code = status.HTTP_200_OK
                return ErpPurchaseOrderRegisterResponse(
                    erp_po_id=raced.id,
                    erp_po_no=raced.erp_po_no,
                    external_po_no=raced.external_po_no,
                    idempotency_key=str(raced.idempotency_key),
                    status=raced.status,
                    idempotent_replay=True,
                    registered_at=ensure_utc(raced.created_at),
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "IDEMPOTENCY_KEY_CONFLICT",
                    "message": "Idempotency-Key was already used with a different request payload.",
                    "details": {"idempotency_key": str(idem_uuid)},
                },
            ) from exc
        raced_ext = db.execute(
            select(ErpPurchaseOrder).where(ErpPurchaseOrder.external_po_no == external_po_no)
        ).scalar_one_or_none()
        if raced_ext is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "DUPLICATE_EXTERNAL_PO_NO",
                    "message": (
                        f"External PO '{external_po_no}' is already registered under a different "
                        "idempotency key."
                    ),
                    "details": {
                        "external_po_no": external_po_no,
                        "existing_erp_po_no": raced_ext.erp_po_no,
                    },
                },
            ) from exc
        raise

    today = date.today()
    for item in payload.items:
        prod = products_by_pn[item.part_number.strip()]
        unit_cost_q2 = quantize_money(item.unit_cost)
        db.add(
            ErpPurchasePriceHistory(
                product_id=prod.id,
                supplier_id=supplier.id,
                unit_price=unit_cost_q2,
                currency=payload.currency,
                source_po_id=po.id,
                effective_date=today,
            )
        )
        mapping = db.execute(
            select(ErpProductSupplier).where(
                ErpProductSupplier.product_id == prod.id,
                ErpProductSupplier.supplier_id == supplier.id,
            )
        ).scalar_one_or_none()
        if mapping is not None:
            mapping.last_unit_price = unit_cost_q2
            db.add(mapping)
        else:
            db.add(
                ErpProductSupplier(
                    product_id=prod.id,
                    supplier_id=supplier.id,
                    last_unit_price=unit_cost_q2,
                    currency=payload.currency,
                    lead_time_days=supplier.default_lead_time_days,
                    is_preferred=False,
                )
            )

    db.commit()
    db.refresh(po)

    response.status_code = status.HTTP_201_CREATED
    return ErpPurchaseOrderRegisterResponse(
        erp_po_id=po.id,
        erp_po_no=po.erp_po_no,
        external_po_no=po.external_po_no,
        idempotency_key=str(po.idempotency_key),
        status=po.status,
        idempotent_replay=False,
        registered_at=ensure_utc(po.created_at),
    )


@router.get("", response_model=ErpPurchaseOrderListResponse)
def list_purchase_orders(
    db: Annotated[Session, Depends(get_db)],
    external_po_no: Annotated[str | None, Query()] = None,
    erp_supplier_code: Annotated[str | None, Query()] = None,
) -> ErpPurchaseOrderListResponse:
    """List registered Mock ERP purchase orders filtered by external_po_no or supplier code."""
    stmt = select(ErpPurchaseOrder, ErpSupplier).join(
        ErpSupplier, ErpSupplier.id == ErpPurchaseOrder.supplier_id
    )
    if external_po_no is not None and external_po_no.strip():
        stmt = stmt.where(ErpPurchaseOrder.external_po_no == external_po_no.strip())
    if erp_supplier_code is not None and erp_supplier_code.strip():
        stmt = stmt.where(ErpSupplier.supplier_code == erp_supplier_code.strip())

    stmt = stmt.order_by(ErpPurchaseOrder.created_at.desc(), ErpPurchaseOrder.id.desc())
    rows = db.execute(stmt).all()
    items = [_serialize_po_detail(po, supplier) for po, supplier in rows]
    return ErpPurchaseOrderListResponse(items=items, total=len(items))


@router.get("/{erp_po_no}", response_model=ErpPurchaseOrderDetailResponse)
def get_purchase_order(
    erp_po_no: str,
    db: Annotated[Session, Depends(get_db)],
) -> ErpPurchaseOrderDetailResponse:
    """Retrieve a single Mock ERP purchase order by erp_po_no."""
    row = db.execute(
        select(ErpPurchaseOrder, ErpSupplier)
        .join(ErpSupplier, ErpSupplier.id == ErpPurchaseOrder.supplier_id)
        .where(ErpPurchaseOrder.erp_po_no == erp_po_no)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "PO_NOT_FOUND",
                "message": f"ERP purchase order '{erp_po_no}' was not found.",
                "details": {"erp_po_no": erp_po_no},
            },
        )
    po, supplier = row
    return _serialize_po_detail(po, supplier)
