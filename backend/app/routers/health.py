"""Healthcheck router verifying PostgreSQL connectivity and Mock ERP reachability."""

from typing import Literal

import httpx
from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok", "error"]
    database: Literal["connected", "disconnected"]
    mock_erp: Literal["connected", "degraded"]


def _check_mock_erp(erp_base_url: str) -> Literal["connected", "degraded"]:
    """Probe Mock ERP health endpoint with a short 2-second timeout."""
    url = f"{erp_base_url.rstrip('/')}/erp/v1/health"
    try:
        with httpx.Client(timeout=2.0) as client:
            resp = client.get(url)
            if resp.status_code == status.HTTP_200_OK:
                return "connected"
    except httpx.HTTPError:
        return "degraded"
    return "degraded"


@router.get("/health", response_model=HealthResponse)
def healthcheck(db: Session = Depends(get_db)) -> HealthResponse | JSONResponse:
    """Check TradeFlow DB via SELECT 1 and Mock ERP health with a 2s timeout."""
    settings = get_settings()
    db_connected = False
    try:
        db.execute(text("SELECT 1"))
        db_connected = True
    except Exception:
        db_connected = False

    mock_erp_status = _check_mock_erp(settings.erp_base_url)

    if not db_connected:
        payload = HealthResponse(
            status="error",
            database="disconnected",
            mock_erp=mock_erp_status,
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(),
        )

    return HealthResponse(
        status="ok",
        database="connected",
        mock_erp=mock_erp_status,
    )
