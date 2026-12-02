from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    database_url: str = ""
    default_webhook_url: str = ""

    batch_max_concurrency: int = 3
    llm_min_interval_seconds: float = 1.2
    enrichment_timeout_seconds: float = 5.0
    llm_timeout_seconds: float = 15.0
    webhook_timeout_seconds: float = 8.0
    max_csv_rows: int = 200
    max_raw_text_chars: int = 15000

    @property
    def resolved_database_url(self) -> str:
        """Return SQLAlchemy-compatible DB URL with psycopg driver for Postgres."""
        url = (self.database_url or "").strip()
        if not url:
            return "sqlite:///./leads.db"
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        if url.startswith("postgresql://") and "+psycopg" not in url:
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
