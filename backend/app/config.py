"""Application configuration loaded from .env via pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed environment settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "INFO"
    api_key: str = ""
    backend_url: str = "http://127.0.0.1:8000"
    default_profile: str = "jewellery"

    # Database
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "root"
    mysql_password: str = ""
    mysql_db: str = "a2_extractor"
    database_url: str = ""
    auto_migrate: bool = False
    retention_days: int = 90

    # Gemini
    gemini_api_key: str = ""
    gemini_api_keys: str = ""  # Optional comma-separated backup keys (Key 2, Key 3, ...)
    model_primary: str = "gemini-3.8-flash"
    model_cheap: str = "gemini-3.5-flash-lite"
    model_escalate: str = "gemini-3.1-pro-preview"
    enable_escalation: bool = False
    embedding_model: str = "gemini-embedding-001"
    embedding_dims: int = 768
    two_pass_mode: bool = False
    prompt_version: str = "v1"
    bills_prompt_version: str = "bills_v4"

    # Preprocessing & Limits
    max_image_side: int = 2000
    max_image_bytes: int = 15_728_640
    max_images_per_job: int = 20
    lines_per_chunk: int = 40
    lines_info: int = 150
    max_items_per_order: int = 300
    per_chunk_timeout_seconds: int = 60

    # Budgets
    job_token_cap: int = 250_000
    daily_token_cap: int = 2_000_000
    monthly_token_cap: int = 20_000_000
    client_token_cap: int = 5_000_000

    # Paths
    uploads_dir: Path = Path("uploads")

    def effective_database_url(self) -> str:
        """Return explicit DATABASE_URL if set, otherwise build MySQL+PyMySQL URL."""
        if self.database_url:
            return self.database_url
        pwd = quote_plus(self.mysql_password)
        user = quote_plus(self.mysql_user)
        return (
            f"mysql+pymysql://{user}:{pwd}@{self.mysql_host}:{self.mysql_port}/{self.mysql_db}"
            "?charset=utf8mb4"
        )


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
