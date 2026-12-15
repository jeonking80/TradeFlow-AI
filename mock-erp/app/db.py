from collections.abc import Generator

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for all mock_erp ORM models."""


def _build_engine(db_url: str) -> Engine:
    connect_args: dict[str, object] = {}
    if db_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    return create_engine(
        db_url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


settings = get_settings()
engine: Engine = _build_engine(settings.MOCK_ERP_DB_URL)
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    class_=Session,
)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db(target_engine: Engine | None = None) -> None:
    """Initialize PostgreSQL sequence and all 6 mock_erp tables idempotently."""
    # Import models so metadata is fully populated before create_all.
    import app.models  # noqa: F401

    bind = target_engine or engine
    if bind.dialect.name == "postgresql":
        with bind.begin() as conn:
            conn.execute(text("CREATE SEQUENCE IF NOT EXISTS seq_erp_po_no START 1"))
    Base.metadata.create_all(bind=bind)
    if bind.dialect.name == "postgresql":
        with bind.begin() as conn:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_erp_purchase_orders_external_po_no "
                    "ON erp_purchase_orders (external_po_no)"
                )
            )
