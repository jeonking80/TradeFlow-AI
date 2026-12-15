from functools import lru_cache
from typing import Literal
from urllib.parse import unquote

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DEV_ERP_API_KEY = "dev-mock-erp-api-key"


class Settings(BaseSettings):
    """Configuration for the standalone Mock ERP service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    MOCK_ERP_DB_URL: str = (
        "postgresql+psycopg://tradeflow:tradeflow_dev_pw@db:5432/mock_erp"
    )
    ERP_API_KEY: str = DEFAULT_DEV_ERP_API_KEY
    ERP_SIMULATION_ENABLED: bool = False
    APP_ENV: Literal["development", "test", "production"] = "development"

    @field_validator("APP_ENV", mode="before")
    @classmethod
    def normalize_app_env(cls, value: object) -> object:
        """Normalize APP_ENV to lowercase trimmed string."""
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("MOCK_ERP_DB_URL")
    @classmethod
    def normalize_db_url(cls, value: str) -> str:
        """Ensure SQLAlchemy uses psycopg v3 when plain postgresql:// is provided."""
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value

    @property
    def erp_simulation_enabled(self) -> bool:
        """Return whether fault-injection simulation hooks are enabled."""
        return self.ERP_SIMULATION_ENABLED

    @property
    def app_env(self) -> Literal["development", "test", "production"]:
        """Return normalized application environment name."""
        return self.APP_ENV


def validate_production_security(settings: Settings) -> None:
    """Fail fast at startup if insecure defaults or simulation flags are active in production."""
    if settings.APP_ENV != "production":
        return

    violations: list[str] = []

    erp_key = settings.ERP_API_KEY.strip()
    if (
        erp_key == DEFAULT_DEV_ERP_API_KEY
        or "change-me" in erp_key.lower()
        or len(erp_key) < 16
    ):
        violations.append(
            "ERP_API_KEY must be a non-default key at least 16 characters long without 'change-me'."
        )

    db_url_lower = unquote(settings.MOCK_ERP_DB_URL).lower()
    if "tradeflow_dev_pw" in db_url_lower or "change-me" in db_url_lower:
        violations.append(
            "MOCK_ERP_DB_URL must not use default development or placeholder credentials."
        )

    if settings.ERP_SIMULATION_ENABLED:
        violations.append("ERP_SIMULATION_ENABLED must be false in production.")

    if violations:
        raise RuntimeError(
            "Mock ERP production security configuration check failed:\n- "
            + "\n- ".join(violations)
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
