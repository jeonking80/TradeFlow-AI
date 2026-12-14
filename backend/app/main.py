"""TradeFlow AI Backend FastAPI application entrypoint."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.core.errors import RequestIDMiddleware, register_exception_handlers
from app.routers import auth, health, users


def create_app() -> FastAPI:
    """Construct and configure the TradeFlow AI FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title="TradeFlow AI Backend",
        version="0.1.0",
        description="Marine Spare Parts Export Trade Operations Platform API",
    )

    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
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

    return app


app = create_app()
