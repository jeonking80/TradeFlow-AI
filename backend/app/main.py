"""TradeFlow AI Backend FastAPI application entrypoint."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings, validate_production_security
from app.core.errors import RequestIDMiddleware, register_exception_handlers
from app.routers import (
    agent,
    analytics,
    auth,
    automation,
    cases,
    customers,
    documents,
    erp,
    health,
    invoices,
    knowledge,
    products,
    purchase_orders,
    quotations,
    settings,
    users,
)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    validate_production_security(get_settings())
    yield


def create_app() -> FastAPI:
    """Construct and configure the TradeFlow AI FastAPI application."""
    app_settings = get_settings()

    app = FastAPI(
        title="TradeFlow AI Backend",
        version="0.1.0",
        description="Marine Spare Parts Export Trade Operations Platform API",
        lifespan=_lifespan,
    )

    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition", "X-Request-ID"],
    )

    register_exception_handlers(app)

    api_prefix = "/api/v1"
    app.include_router(health.router, prefix=api_prefix)
    app.include_router(auth.router, prefix=api_prefix)
    app.include_router(users.router, prefix=f"{api_prefix}/users")
    # Alias matching docs/03_api_specification.md section 3.1 (/api/v1/auth/users)
    app.include_router(
        users.router,
        prefix=f"{api_prefix}/auth/users",
        include_in_schema=False,
    )
    app.include_router(customers.router, prefix=api_prefix)
    app.include_router(products.router, prefix=api_prefix)
    app.include_router(documents.router, prefix=api_prefix)
    app.include_router(cases.router, prefix=api_prefix)
    app.include_router(quotations.router, prefix=api_prefix)
    app.include_router(purchase_orders.router, prefix=api_prefix)
    app.include_router(invoices.router, prefix=api_prefix)
    app.include_router(agent.router, prefix=api_prefix)
    app.include_router(knowledge.router, prefix=api_prefix)
    app.include_router(erp.router, prefix=api_prefix)
    app.include_router(automation.router, prefix=api_prefix)
    app.include_router(analytics.router, prefix=api_prefix)
    app.include_router(settings.router, prefix=api_prefix)

    return app


app = create_app()
