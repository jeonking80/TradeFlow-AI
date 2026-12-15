"""Application configuration loaded via pydantic-settings."""

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Canonical TradeFlow AI backend configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Database
    tradeflow_db_url: str = Field(
        default="postgresql+psycopg://tradeflow:tradeflow_dev_pw@localhost:5432/tradeflow",
        alias="TRADEFLOW_DB_URL",
    )

    # JWT Authentication
    jwt_secret_key: str = Field(
        default="tradeflow-local-dev-jwt-secret-key-32bytes",
        alias="JWT_SECRET_KEY",
    )
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_expire_minutes: int = Field(default=480, alias="JWT_EXPIRE_MINUTES")

    # Mock ERP Integration
    erp_base_url: str = Field(default="http://mock-erp:8001", alias="ERP_BASE_URL")
    erp_api_key: str = Field(default="dev-mock-erp-api-key", alias="ERP_API_KEY")
    erp_simulation_enabled: bool = Field(default=True, alias="ERP_SIMULATION_ENABLED")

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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
