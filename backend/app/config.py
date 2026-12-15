"""Application configuration loaded via pydantic-settings."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import unquote

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DEV_JWT_SECRET = "tradeflow-local-dev-jwt-secret-key-32bytes"
DEFAULT_DEV_ERP_API_KEY = "dev-mock-erp-api-key"


class Settings(BaseSettings):
    """Canonical TradeFlow AI backend configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Environment
    app_env: Literal["development", "test", "production"] = Field(
        default="development",
        alias="APP_ENV",
    )

    # Database
    tradeflow_db_url: str = Field(
        default="postgresql+psycopg://tradeflow:tradeflow_dev_pw@localhost:5432/tradeflow",
        alias="TRADEFLOW_DB_URL",
    )

    # JWT Authentication
    jwt_secret_key: str = Field(
        default=DEFAULT_DEV_JWT_SECRET,
        alias="JWT_SECRET_KEY",
    )
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_expire_minutes: int = Field(default=480, alias="JWT_EXPIRE_MINUTES")

    # Mock ERP Integration
    erp_base_url: str = Field(default="http://mock-erp:8001", alias="ERP_BASE_URL")
    erp_api_key: str = Field(default=DEFAULT_DEV_ERP_API_KEY, alias="ERP_API_KEY")
    erp_simulation_enabled: bool = Field(default=False, alias="ERP_SIMULATION_ENABLED")

    # Google Gemini API
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-3.5-flash-lite", alias="GEMINI_MODEL")
    gemini_embedding_model: str = Field(
        default="gemini-embedding-2",
        alias="GEMINI_EMBEDDING_MODEL",
    )
    gemini_embedding_dim: int = Field(default=768, alias="GEMINI_EMBEDDING_DIM")
    llm_pii_masking_enabled: bool = Field(default=True, alias="LLM_PII_MASKING_ENABLED")

    # CORS
    cors_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
        alias="CORS_ORIGINS",
    )

    # Local storage path & upload limits
    storage_dir: str = Field(default="/app/uploads", alias="STORAGE_DIR")
    max_upload_bytes: int = Field(default=20 * 1024 * 1024, alias="MAX_UPLOAD_BYTES")

    @field_validator("app_env", mode="before")
    @classmethod
    def normalize_app_env(cls, value: object) -> object:
        """Normalize APP_ENV to lowercase trimmed string."""
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("tradeflow_db_url")
    @classmethod
    def normalize_db_url(cls, value: str) -> str:
        """Ensure SQLAlchemy uses psycopg v3 driver when plain postgresql:// is supplied."""
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def resolved_storage_dir(self) -> Path:
        """Resolve writable upload storage directory, falling back to backend/storage/uploads."""
        target = Path(self.storage_dir)
        try:
            target.mkdir(parents=True, exist_ok=True)
            if os.access(target, os.W_OK):
                return target
        except OSError:
            pass
        fallback = Path(__file__).resolve().parents[1] / "storage" / "uploads"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def validate_production_security(settings: Settings) -> None:
    """Fail fast at startup if insecure defaults or dev flags are active in production."""
    if settings.app_env != "production":
        return

    violations: list[str] = []

    jwt_secret = settings.jwt_secret_key.strip()
    if (
        jwt_secret == DEFAULT_DEV_JWT_SECRET
        or "change-me" in jwt_secret.lower()
        or len(jwt_secret.encode("utf-8")) < 32
    ):
        violations.append(
            "JWT_SECRET_KEY must be a non-default secret at least 32 bytes long "
            "without 'change-me'."
        )

    erp_key = settings.erp_api_key.strip()
    if (
        erp_key == DEFAULT_DEV_ERP_API_KEY
        or "change-me" in erp_key.lower()
        or len(erp_key) < 16
    ):
        violations.append(
            "ERP_API_KEY must be a non-default key at least 16 characters long without 'change-me'."
        )

    db_url_lower = unquote(settings.tradeflow_db_url).lower()
    if "tradeflow_dev_pw" in db_url_lower or "change-me" in db_url_lower:
        violations.append(
            "TRADEFLOW_DB_URL must not use default development or placeholder credentials."
        )

    if settings.erp_simulation_enabled:
        violations.append("ERP_SIMULATION_ENABLED must be false in production.")

    origins = settings.cors_origin_list
    if not origins or "*" in origins:
        violations.append(
            "CORS_ORIGINS must specify explicit allowed origins and must not be empty or '*'."
        )

    if violations:
        raise RuntimeError(
            "Production security configuration check failed:\n- " + "\n- ".join(violations)
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
