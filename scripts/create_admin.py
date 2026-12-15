#!/usr/bin/env python3
"""Bootstrap an initial administrator account for TradeFlow AI production deployments.

In production (`APP_ENV=production`), `python -m app.seed` intentionally refuses to create
weak local demo accounts (`manager@tradeflow.local` / `staff@tradeflow.local`). Use this CLI
to provision the first `MANAGER` account with a strong password policy.

Supported execution modes:
  1. Host Python:
       backend/.venv/bin/python scripts/create_admin.py --email admin@company.com
  2. Inside the production backend container:
       docker compose -f docker-compose.prod.yml exec backend \\
           python /app/scripts/create_admin.py --email admin@company.com
  3. Non-interactive via environment variables:
       docker compose -f docker-compose.prod.yml exec \\
           -e ADMIN_EMAIL=admin@company.com \\
           -e ADMIN_NAME="Overseas Sales Director" \\
           -e ADMIN_PASSWORD="<strong-secret>" \\
           backend python /app/scripts/create_admin.py

Security notice:
  Prefer the interactive prompt (`getpass`) or the `ADMIN_PASSWORD` environment variable.
  Avoid passing `--password` on the command line because argv values may be recorded in shell
  history or exposed to other local users via process listings (`ps`).
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
from pathlib import Path


def _ensure_backend_on_syspath() -> None:
    """Resolve the TradeFlow backend package root on both host and Docker container layouts."""
    script_root = Path(__file__).resolve().parent.parent
    for candidate in (script_root / "backend", script_root, Path("/app")):
        if (candidate / "app" / "core" / "security.py").is_file():
            candidate_str = str(candidate)
            if candidate_str not in sys.path:
                sys.path.insert(0, candidate_str)
            return


_ensure_backend_on_syspath()

from app.core.security import hash_password
from app.db import SessionLocal, build_engine
from app.models.enums import UserRole
from app.models.master import User
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

DEFAULT_ADMIN_NAME = "System Administrator"
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_BYTES = 72
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
FORBIDDEN_DEMO_PASSWORDS: frozenset[str] = frozenset(
    {
        "manager1234!",
        "staff1234!",
    }
)


class AdminUserExistsError(ValueError):
    """Raised when the target email already exists and password update was not requested."""


def validate_admin_email(email: str) -> str:
    """Validate email syntax and return a normalized lowercase address."""
    normalized = email.strip().lower()
    if not normalized or len(normalized) > 255 or not EMAIL_PATTERN.match(normalized):
        raise ValueError(
            "Invalid email address format. Expected a valid address such as 'admin@company.com'."
        )
    return normalized


def validate_admin_name(name: str) -> str:
    """Validate and normalize the administrator's display name."""
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Admin name must not be empty.")
    if len(cleaned) > 100:
        raise ValueError("Admin name must not exceed 100 characters.")
    return cleaned


def validate_admin_password(password: str) -> str:
    """Enforce production password complexity and reject known local demo passwords.

    Never echoes or embeds the plaintext password in error messages.
    """
    if not password:
        raise ValueError("Password must not be empty.")

    if password.strip().lower() in FORBIDDEN_DEMO_PASSWORDS:
        raise ValueError(
            "Password must not use a known local demo password. Choose a unique strong password."
        )

    violations: list[str] = []
    if len(password) < MIN_PASSWORD_LENGTH:
        violations.append(f"at least {MIN_PASSWORD_LENGTH} characters")
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        violations.append(f"at most {MAX_PASSWORD_BYTES} UTF-8 bytes")
    if not any(ch.isupper() for ch in password):
        violations.append("at least 1 uppercase letter")
    if not any(ch.islower() for ch in password):
        violations.append("at least 1 lowercase letter")
    if not any(ch.isdigit() for ch in password):
        violations.append("at least 1 digit")
    if not any(not ch.isalnum() and not ch.isspace() for ch in password):
        violations.append("at least 1 special character")

    if violations:
        raise ValueError("Password does not meet security policy: must contain " + ", ".join(violations) + ".")
    return password


def parse_admin_role(role: str | UserRole) -> UserRole:
    """Parse and validate the account role (`MANAGER` or `STAFF`)."""
    if isinstance(role, UserRole):
        return role
    normalized = role.strip().upper()
    try:
        return UserRole(normalized)
    except ValueError as exc:
        allowed = ", ".join(member.value for member in UserRole)
        raise ValueError(f"Invalid role '{role}'. Allowed roles: {allowed}.") from exc


def create_admin_user(
    db: Session,
    *,
    email: str,
    password: str,
    full_name: str = DEFAULT_ADMIN_NAME,
    role: UserRole | str = UserRole.MANAGER,
    update_password: bool = False,
) -> tuple[User, bool]:
    """Create a production admin user or rotate an existing user's password.

    Returns:
        (user, created) where `created` is True when a new account was inserted and
        False when an existing account's password was updated via `update_password=True`.
    """
    normalized_email = validate_admin_email(email)
    validated_name = validate_admin_name(full_name)
    validated_password = validate_admin_password(password)
    parsed_role = parse_admin_role(role)

    existing = db.execute(
        select(User).where(func.lower(User.email) == normalized_email)
    ).scalar_one_or_none()

    if existing is not None:
        if not update_password:
            raise AdminUserExistsError(
                f"User '{normalized_email}' already exists (id={existing.id}, role={existing.role.value}). "
                "Re-run with --update-password to rotate the password and ensure the account is active."
            )
        existing.password_hash = hash_password(validated_password)
        existing.is_active = True
        db.add(existing)
        db.commit()
        db.refresh(existing)
        return existing, False

    user = User(
        email=normalized_email,
        password_hash=hash_password(validated_password),
        full_name=validated_name,
        role=parsed_role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user, True


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Create the initial TradeFlow AI administrator account for production deployments "
            "(where `python -m app.seed` is disabled)."
        ),
        epilog=(
            "Security tip: Prefer setting ADMIN_PASSWORD in the environment or using the "
            "interactive password prompt instead of passing --password on the command line."
        ),
    )
    parser.add_argument(
        "--email",
        default=None,
        help="Administrator email address (fallback: ADMIN_EMAIL env var or interactive prompt)",
    )
    parser.add_argument(
        "--name",
        default=None,
        help=f"Administrator full name (fallback: ADMIN_NAME env var; default: {DEFAULT_ADMIN_NAME!r})",
    )
    parser.add_argument(
        "--password",
        default=None,
        help=(
            "Administrator password (WARNING: avoid passing secrets via CLI argv; "
            "prefer ADMIN_PASSWORD env var or interactive prompt)"
        ),
    )
    parser.add_argument(
        "--role",
        default=None,
        help="Account role: MANAGER or STAFF (fallback: ADMIN_ROLE env var; default: MANAGER)",
    )
    parser.add_argument(
        "--update-password",
        action="store_true",
        help="If the user already exists, update their password and ensure is_active=True",
    )
    parser.add_argument(
        "--db-url",
        default=None,
        help="Optional override for TRADEFLOW_DB_URL",
    )
    return parser


def _resolve_email(cli_email: str | None) -> str:
    if cli_email is not None:
        return cli_email
    env_email = os.environ.get("ADMIN_EMAIL", "").strip()
    if env_email:
        return env_email
    if sys.stdin.isatty():
        return input("Admin email: ").strip()
    raise ValueError("Admin email is required. Provide --email or set ADMIN_EMAIL.")


def _resolve_password(cli_password: str | None) -> str:
    if cli_password is not None:
        print(
            "[create_admin] WARNING: Passing --password on CLI argv may expose secrets in "
            "shell history or process listings. Prefer ADMIN_PASSWORD or the interactive prompt.",
            file=sys.stderr,
        )
        return cli_password

    env_password = os.environ.get("ADMIN_PASSWORD")
    if env_password:
        return env_password

    try:
        password = getpass.getpass("Admin password (min 12 chars, upper/lower/digit/symbol): ")
        confirm = getpass.getpass("Confirm admin password: ")
    except (EOFError, KeyboardInterrupt) as exc:
        raise ValueError(
            "Password input aborted. Set ADMIN_PASSWORD or run in an interactive terminal."
        ) from exc

    if password != confirm:
        raise ValueError("Passwords do not match.")
    return password


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning 0 on success and non-zero on error."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        raw_email = _resolve_email(args.email)
        raw_name = args.name or os.environ.get("ADMIN_NAME") or DEFAULT_ADMIN_NAME
        raw_role = args.role or os.environ.get("ADMIN_ROLE") or UserRole.MANAGER.value
        raw_password = _resolve_password(args.password)

        # Validate inputs before opening a database connection.
        validate_admin_email(raw_email)
        validate_admin_name(raw_name)
        parse_admin_role(raw_role)
        validate_admin_password(raw_password)
    except ValueError as exc:
        print(f"[create_admin] ERROR: {exc}", file=sys.stderr)
        return 1

    custom_engine = build_engine(args.db_url) if args.db_url else None
    session_factory = (
        sessionmaker(
            bind=custom_engine,
            class_=Session,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
        if custom_engine is not None
        else SessionLocal
    )

    session = session_factory()
    try:
        user, created = create_admin_user(
            session,
            email=raw_email,
            password=raw_password,
            full_name=raw_name,
            role=raw_role,
            update_password=args.update_password,
        )
    except AdminUserExistsError as exc:
        session.rollback()
        print(f"[create_admin] ERROR: {exc}", file=sys.stderr)
        return 1
    except (SQLAlchemyError, ValueError) as exc:
        session.rollback()
        print(
            f"[create_admin] ERROR: Failed to bootstrap admin user ({type(exc).__name__}: {exc})",
            file=sys.stderr,
        )
        return 1
    finally:
        session.close()
        if custom_engine is not None:
            custom_engine.dispose()

    action = "Created" if created else "Updated password for"
    print(
        f"[create_admin] {action} {user.role.value} account: {user.email} "
        f"(id={user.id}, name={user.full_name!r}, is_active={user.is_active})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
