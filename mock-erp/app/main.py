import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.config import get_settings, validate_production_security
from app.db import init_db
from app.routers import (
    admin,
    health,
    inventory,
    products,
    purchase_orders,
    purchase_prices,
    suppliers,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_production_security(get_settings())
    init_db()
    yield


app = FastAPI(
    title="TradeFlow Mock ERP Service",
    version="0.1.0",
    description="Standalone portfolio Mock ERP REST service (/erp/v1/*).",
    lifespan=lifespan,
)


@app.middleware("http")
async def attach_request_id(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:16]}"
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


def _get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:16]}")


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    request_id = _get_request_id(request)
    if isinstance(exc.detail, dict):
        code = str(exc.detail.get("code", "HTTP_ERROR"))
        message = str(exc.detail.get("message", "Request failed."))
        details = exc.detail.get("details") or {}
    else:
        code = "HTTP_ERROR"
        message = str(exc.detail)
        details = {}

    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": code,
            "message": message,
            "details": details,
            "request_id": request_id,
        },
    )


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    request_id = _get_request_id(request)
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "code": "REQUEST_SCHEMA_ERROR",
            "message": "Request validation failed.",
            "details": {"errors": exc.errors()},
            "request_id": request_id,
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    request_id = _get_request_id(request)
    logger.exception("Unhandled Mock ERP error (request_id=%s): %s", request_id, exc.__class__.__name__)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "code": "INTERNAL_SERVER_ERROR",
            "message": "An unexpected internal server error occurred.",
            "details": {},
            "request_id": request_id,
        },
    )


app.include_router(health.router, prefix="/erp/v1")
app.include_router(products.router, prefix="/erp/v1")
app.include_router(inventory.router, prefix="/erp/v1")
app.include_router(suppliers.router, prefix="/erp/v1")
app.include_router(purchase_prices.router, prefix="/erp/v1")
app.include_router(purchase_orders.router, prefix="/erp/v1")
app.include_router(admin.router, prefix="/erp/v1")
