"""Pytest fixtures for TradeFlow AI backend tests."""

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable

from app.core.security import create_access_token
from app.db import get_db
from app.main import create_app
from app.models.agent import AgentRun, AgentToolCall, EmailDraft, PendingClarification
from app.models.cases import Document, RfqCase, RfqCaseItem
from app.models.enums import UserRole
from app.models.master import Customer, ProductCache, ProductTradeMeta, User
from app.models.operations import (
    ErpSyncLog,
    KnowledgeChunk,
    KnowledgeDocument,
    RagQueryAuditLog,
    SystemSetting,
)
from app.models.procurement import SupplierQuote, SupplierQuoteItem, SupplierRfq
from app.models.trade_docs import (
    CommercialInvoice,
    PurchaseOrder,
    PurchaseOrderItem,
    Quotation,
    QuotationItem,
)
from app.seed import seed_database


@compiles(CreateTable, "sqlite")
def _compile_create_table_sqlite(
    element: CreateTable,
    compiler: object,
    **kw: object,
) -> str:
    """Strip PostgreSQL-only casts/defaults when compiling DDL for in-memory SQLite unit tests."""
    ddl: str = compiler.visit_create_table(element, **kw)  # type: ignore[attr-defined]
    return ddl.replace("::jsonb", "").replace(" DEFAULT gen_random_uuid()", "")


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    """Provide a clean in-memory SQLite session with seeded demo master data."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    for model_cls in (
        User,
        Customer,
        ProductCache,
        ProductTradeMeta,
        RfqCase,
        RfqCaseItem,
        Document,
        SupplierRfq,
        SupplierQuote,
        SupplierQuoteItem,
        AgentRun,
        AgentToolCall,
        PendingClarification,
        EmailDraft,
        Quotation,
        QuotationItem,
        PurchaseOrder,
        PurchaseOrderItem,
        CommercialInvoice,
        ErpSyncLog,
        KnowledgeDocument,
        KnowledgeChunk,
        RagQueryAuditLog,
        SystemSetting,
    ):
        model_cls.__table__.create(bind=engine)

    TestingSessionLocal = sessionmaker(
        bind=engine,
        class_=Session,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    session = TestingSessionLocal()
    try:
        seed_database(session)
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """Provide a FastAPI TestClient wired to the isolated test DB session."""
    app = create_app()

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def staff_token(db_session: Session) -> str:
    """Return a valid JWT bearer token for the seeded STAFF demo user."""
    user = db_session.query(User).filter(User.email == "staff@tradeflow.local").one()
    token, _ = create_access_token(user_id=user.id, email=user.email, role=UserRole.STAFF)
    return token


@pytest.fixture()
def manager_token(db_session: Session) -> str:
    """Return a valid JWT bearer token for the seeded MANAGER demo user."""
    user = db_session.query(User).filter(User.email == "manager@tradeflow.local").one()
    token, _ = create_access_token(user_id=user.id, email=user.email, role=UserRole.MANAGER)
    return token
