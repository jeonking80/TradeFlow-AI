from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import verify_erp_api_key
from app.db import get_db

router = APIRouter(tags=["health"])


@router.get("/health")
def erp_health(db: Annotated[Session, Depends(get_db)]) -> dict[str, str]:
    """Unauthenticated healthcheck verifying live mock_erp database connectivity."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "ERP_DATABASE_UNAVAILABLE",
                "message": "Mock ERP database connectivity check failed.",
                "details": {"error": str(exc.__class__.__name__)},
            },
        ) from exc

    return {
        "status": "ok",
        "service": "mock-erp",
        "database": "connected",
    }


@router.get("/auth-check", dependencies=[Depends(verify_erp_api_key)])
def erp_auth_check() -> dict[str, str]:
    """Protected endpoint for verifying X-ERP-API-Key enforcement."""
    return {
        "status": "authenticated",
        "service": "mock-erp",
    }
