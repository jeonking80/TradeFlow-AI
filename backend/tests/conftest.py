"""Pytest fixtures for TradeFlow AI backend tests."""

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db import get_db
from app.main import create_app
from app.models.enums import UserRole
from app.models.master import User
from app.models.operations import SystemSetting
from app.seed import seed_database


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    """Provide a clean in-memory SQLite session with seeded demo users and settings."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    User.__table__.create(bind=engine)
    SystemSetting.__table__.create(bind=engine)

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
