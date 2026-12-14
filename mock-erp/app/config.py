from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    ERP_API_KEY: str = "dev-mock-erp-api-key"
    ERP_SIMULATION_ENABLED: bool = True
    APP_ENV: str = "development"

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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
