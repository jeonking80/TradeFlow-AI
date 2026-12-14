"""Authentication, seed idempotency, pagination, password limits, and RBAC tests."""

import jwt
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.security import create_access_token
from app.models.enums import UserRole
from app.models.master import Customer, ProductCache, ProductTradeMeta, User
from app.models.operations import SystemSetting
from app.seed import CANONICAL_SYSTEM_SETTINGS, seed_database


def test_seed_is_idempotent(db_session: Session) -> None:
    assert db_session.query(User).count() == 2
    assert db_session.query(SystemSetting).count() == 12
    assert db_session.query(Customer).count() == 2
    assert db_session.query(ProductCache).count() == 5
    assert db_session.query(ProductTradeMeta).count() == 5

    second_run = seed_database(db_session)
    assert second_run == {
        "users_created": 0,
        "settings_created": 0,
        "customers_created": 0,
        "products_created": 0,
        "trade_meta_created": 0,
    }
    assert db_session.query(User).count() == 2
    assert db_session.query(SystemSetting).count() == len(CANONICAL_SYSTEM_SETTINGS)
    assert db_session.query(Customer).count() == 2
    assert db_session.query(ProductCache).count() == 5
    assert db_session.query(ProductTradeMeta).count() == 5


def test_login_success_staff_and_manager(client: TestClient) -> None:
    resp_staff = client.post(
        "/api/v1/auth/login",
        json={"email": "staff@tradeflow.local", "password": "Staff1234!"},
    )
    assert resp_staff.status_code == 200
    body = resp_staff.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 480 * 60
    assert body["access_token"]
    assert body["user"]["email"] == "staff@tradeflow.local"
    assert body["user"]["full_name"] == "Kim Minsoo"
    assert body["user"]["role"] == "STAFF"
    assert body["user"]["is_active"] is True
    assert isinstance(body["user"]["id"], int)

    resp_mgr = client.post(
        "/api/v1/auth/login",
        json={"email": "manager@tradeflow.local", "password": "Manager1234!"},
    )
    assert resp_mgr.status_code == 200
    mgr_body = resp_mgr.json()
    assert mgr_body["user"]["full_name"] == "Park Jihoon"
    assert mgr_body["user"]["role"] == "MANAGER"


def test_login_invalid_credentials_returns_flat_401_payload(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "staff@tradeflow.local", "password": "WrongPassword!"},
    )
    assert resp.status_code == 401
    payload = resp.json()
    assert "error" not in payload
    assert payload["code"] == "UNAUTHORIZED"
    assert payload["message"]
    assert payload["request_id"]
    assert resp.headers["X-Request-ID"] == payload["request_id"]


def test_auth_me_200_and_401(client: TestClient, staff_token: str) -> None:
    # Missing token -> 401
    resp_missing = client.get("/api/v1/auth/me")
    assert resp_missing.status_code == 401
    assert resp_missing.json()["code"] == "UNAUTHORIZED"

    # Invalid token -> 401
    resp_bad = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer not-a-valid-jwt"},
    )
    assert resp_bad.status_code == 401
    assert resp_bad.json()["code"] == "UNAUTHORIZED"

    # Token missing exp claim -> 401
    settings = get_settings()
    no_exp_token = jwt.encode(
        {"sub": "1", "email": "staff@tradeflow.local", "role": "STAFF"},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    resp_no_exp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {no_exp_token}"},
    )
    assert resp_no_exp.status_code == 401
    assert resp_no_exp.json()["code"] == "UNAUTHORIZED"

    # Expired token -> 401 TOKEN_EXPIRED
    expired_token, _ = create_access_token(
        user_id=1,
        email="staff@tradeflow.local",
        role=UserRole.STAFF,
        expires_minutes=-5,
    )
    resp_exp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert resp_exp.status_code == 401
    assert resp_exp.json()["code"] == "TOKEN_EXPIRED"

    # Valid token -> 200
    resp_ok = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {staff_token}"},
    )
    assert resp_ok.status_code == 200
    assert resp_ok.json()["email"] == "staff@tradeflow.local"
    assert resp_ok.json()["role"] == "STAFF"


def test_users_rbac_pagination_and_self_protection(
    client: TestClient,
    db_session: Session,
    staff_token: str,
    manager_token: str,
) -> None:
    # Unauthenticated -> 401
    assert client.get("/api/v1/users").status_code == 401

    # STAFF -> 403 on GET, POST, PATCH
    staff_headers = {"Authorization": f"Bearer {staff_token}"}
    resp_list_staff = client.get("/api/v1/users", headers=staff_headers)
    assert resp_list_staff.status_code == 403
    assert resp_list_staff.json()["code"] == "MANAGER_APPROVAL_REQUIRED"

    resp_create_staff = client.post(
        "/api/v1/users",
        headers=staff_headers,
        json={
            "email": "new@tradeflow.local",
            "password": "Password123!",
            "full_name": "New User",
            "role": "STAFF",
        },
    )
    assert resp_create_staff.status_code == 403

    resp_patch_staff = client.patch(
        "/api/v1/users/1",
        headers=staff_headers,
        json={"role": "MANAGER"},
    )
    assert resp_patch_staff.status_code == 403

    # MANAGER -> 200 on GET with pagination fields
    mgr_headers = {"Authorization": f"Bearer {manager_token}"}
    resp_list_mgr = client.get("/api/v1/users?page=1&page_size=1", headers=mgr_headers)
    assert resp_list_mgr.status_code == 200
    list_body = resp_list_mgr.json()
    assert list_body["total"] == 2
    assert list_body["page"] == 1
    assert list_body["page_size"] == 1
    assert list_body["total_pages"] == 2
    assert len(list_body["items"]) == 1

    # MANAGER -> 201 on POST
    resp_create_mgr = client.post(
        "/api/v1/users",
        headers=mgr_headers,
        json={
            "email": "operator@tradeflow.local",
            "password": "Operator123!",
            "full_name": "Lee Seoyeon",
            "role": "STAFF",
        },
    )
    assert resp_create_mgr.status_code == 201
    created = resp_create_mgr.json()
    assert created["email"] == "operator@tradeflow.local"
    assert created["role"] == "STAFF"
    new_user_id = created["id"]

    # Duplicate email -> 409
    resp_dup = client.post(
        "/api/v1/users",
        headers=mgr_headers,
        json={
            "email": "operator@tradeflow.local",
            "password": "Operator123!",
            "full_name": "Duplicate",
            "role": "STAFF",
        },
    )
    assert resp_dup.status_code == 409
    assert resp_dup.json()["code"] == "DUPLICATE_EMAIL"

    # MANAGER cannot demote or deactivate themselves -> 400 VALIDATION_ERROR
    manager_user = db_session.query(User).filter(User.email == "manager@tradeflow.local").one()
    resp_self_demote = client.patch(
        f"/api/v1/users/{manager_user.id}",
        headers=mgr_headers,
        json={"role": "STAFF"},
    )
    assert resp_self_demote.status_code == 400
    assert resp_self_demote.json()["code"] == "VALIDATION_ERROR"

    resp_self_deactivate = client.patch(
        f"/api/v1/users/{manager_user.id}",
        headers=mgr_headers,
        json={"is_active": False},
    )
    assert resp_self_deactivate.status_code == 400
    assert resp_self_deactivate.json()["code"] == "VALIDATION_ERROR"

    # MANAGER -> 200 on PATCH another user (promote & deactivate)
    resp_patch_mgr = client.patch(
        f"/api/v1/users/{new_user_id}",
        headers=mgr_headers,
        json={"role": "MANAGER", "is_active": False},
    )
    assert resp_patch_mgr.status_code == 200
    assert resp_patch_mgr.json()["role"] == "MANAGER"
    assert resp_patch_mgr.json()["is_active"] is False

    # Inactive user cannot log in (401)
    resp_inactive_login = client.post(
        "/api/v1/auth/login",
        json={"email": "operator@tradeflow.local", "password": "Operator123!"},
    )
    assert resp_inactive_login.status_code == 401

    # Nonexistent user -> 404
    resp_not_found = client.patch(
        "/api/v1/users/99999",
        headers=mgr_headers,
        json={"full_name": "Ghost"},
    )
    assert resp_not_found.status_code == 404
    assert resp_not_found.json()["code"] == "RESOURCE_NOT_FOUND"


def test_bcrypt_72_byte_password_limit_returns_422(
    client: TestClient,
    manager_token: str,
) -> None:
    overlong_ascii = "A" * 73
    overlong_utf8 = "가" * 25  # 75 UTF-8 bytes
    mgr_headers = {"Authorization": f"Bearer {manager_token}"}

    resp_login = client.post(
        "/api/v1/auth/login",
        json={"email": "staff@tradeflow.local", "password": overlong_ascii},
    )
    assert resp_login.status_code == 422
    assert resp_login.json()["code"] == "REQUEST_SCHEMA_ERROR"

    resp_create = client.post(
        "/api/v1/users",
        headers=mgr_headers,
        json={
            "email": "longpw@tradeflow.local",
            "password": overlong_utf8,
            "full_name": "Long Password",
            "role": "STAFF",
        },
    )
    assert resp_create.status_code == 422
    assert resp_create.json()["code"] == "REQUEST_SCHEMA_ERROR"

    resp_patch = client.patch(
        "/api/v1/users/1",
        headers=mgr_headers,
        json={"password": overlong_ascii},
    )
    assert resp_patch.status_code == 422
    assert resp_patch.json()["code"] == "REQUEST_SCHEMA_ERROR"
