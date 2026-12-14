"""Standardized application exception hierarchy, X-Request-ID middleware, and FastAPI handlers."""

from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response


class AppError(Exception):
    """Base structured error mapped to TradeFlow's standard error JSON envelope."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    default_code: str = "INTERNAL_SERVER_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        if status_code is not None:
            self.status_code = status_code
        self.details: dict[str, Any] | list[Any] = details if details is not None else {}


class ValidationError(AppError):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "VALIDATION_ERROR"


class UnauthorizedError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    default_code = "UNAUTHORIZED"


class ForbiddenError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "FORBIDDEN"


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    default_code = "RESOURCE_NOT_FOUND"


class ConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "CONFLICT"


class InvalidStateTransitionError(ConflictError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "INVALID_STATE_TRANSITION"


class ErpUnavailableError(AppError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "ERP_UNAVAILABLE"


class ErpRequestError(AppError):
    status_code = status.HTTP_502_BAD_GATEWAY
    default_code = "ERP_REQUEST_FAILED"


class ServiceUnavailableError(AppError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "SERVICE_UNAVAILABLE"


class LlmUnavailableError(ServiceUnavailableError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "LLM_UNAVAILABLE"


class OcrUnavailableError(ServiceUnavailableError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "OCR_UNAVAILABLE"


def get_request_id(request: Request) -> str:
    """Retrieve or generate a correlation request ID for the current request."""
    req_id = getattr(request.state, "request_id", None)
    if isinstance(req_id, str) and req_id:
        return req_id
    generated = f"req_{uuid4().hex[:20]}"
    request.state.request_id = generated
    return generated


def build_error_payload(
    *,
    code: str,
    message: str,
    details: dict[str, Any] | list[Any],
    request_id: str,
) -> dict[str, Any]:
    """Build the canonical flat TradeFlow error response payload."""
    return {
        "code": code,
        "message": message,
        "details": details,
        "request_id": request_id,
    }


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Attach X-Request-ID to every request state and HTTP response."""

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        incoming = request.headers.get("X-Request-ID")
        if incoming and incoming.strip():
            request_id = incoming.strip()
        else:
            request_id = f"req_{uuid4().hex[:20]}"
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers returning the standard JSON error envelope."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        request_id = get_request_id(request)
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(
                code=exc.code,
                message=exc.message,
                details=exc.details,
                request_id=request_id,
            ),
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        request_id = get_request_id(request)
        sanitized_errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": str(err.get("msg", "")),
                "type": str(err.get("type", "")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=build_error_payload(
                code="REQUEST_SCHEMA_ERROR",
                message="Request payload validation failed.",
                details={"errors": sanitized_errors},
                request_id=request_id,
            ),
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        request_id = get_request_id(request)
        status_code_map = {
            status.HTTP_400_BAD_REQUEST: "BAD_REQUEST",
            status.HTTP_401_UNAUTHORIZED: "UNAUTHORIZED",
            status.HTTP_403_FORBIDDEN: "FORBIDDEN",
            status.HTTP_404_NOT_FOUND: "RESOURCE_NOT_FOUND",
            status.HTTP_405_METHOD_NOT_ALLOWED: "METHOD_NOT_ALLOWED",
            status.HTTP_409_CONFLICT: "CONFLICT",
        }
        code = status_code_map.get(exc.status_code, "HTTP_ERROR")
        message = str(exc.detail) if exc.detail else "HTTP error occurred."
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(
                code=code,
                message=message,
                details={},
                request_id=request_id,
            ),
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, _exc: Exception) -> JSONResponse:
        request_id = get_request_id(request)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=build_error_payload(
                code="INTERNAL_SERVER_ERROR",
                message="An unexpected internal server error occurred.",
                details={},
                request_id=request_id,
            ),
            headers={"X-Request-ID": request_id},
        )
