"""Centralized application settings loaded from environment / .env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root: .../Alumnx_Project
ROOT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Typed, validated configuration. Never log or expose secret fields."""

    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_name: str = "Alumnx Connect AI"
    api_prefix: str = "/api/v1"
    log_level: str = "INFO"
    allowed_origins: str = "http://localhost:3000"

    # Gemini Competition Gateway
    gemini_fde_talent_hunt_key: str = Field(default="", repr=False)
    gemini_base_url: str = "https://fde-talent-hunt-geminikeys.onrender.com"
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_model: str = "gemini-3.1-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_max_output_tokens: int = Field(default=1024, ge=64, le=4096)
    gemini_timeout_seconds: int = Field(default=30, ge=5, le=120)

    # Budget & Rate Limits
    gemini_monthly_budget_usd: float = Field(default=0.55, gt=0.0)
    gemini_budget_alert_ratio: float = Field(default=0.75, gt=0.0, le=1.0)
    gemini_rpm_limit: int = Field(default=25, ge=1, le=30)
    gemini_max_request_bytes: int = Field(default=200_000, ge=1_000, le=200_000)

    # Knowledge Base & Vector Store
    alumnx_kb_doc_url: str = ""
    chroma_persist_dir: str = str(ROOT_DIR / "backend" / "data" / "chroma_db")
    chroma_collection_name: str = "alumnx_kb_v1"
    rag_top_k: int = Field(default=5, ge=1, le=20)
    rag_relevance_threshold: float = Field(default=0.35, ge=0.0, le=1.0)
    rag_auto_ingest_on_empty: bool = False

    # Alumnx MCP (backend ONLY)
    alumnx_mcp_url: str = Field(default="", repr=False)
    alumnx_mcp_timeout_seconds: int = Field(default=20, ge=5, le=60)

    # Databases
    database_url: str = Field(default="sqlite:///:memory:", repr=False)
    test_database_url: str = "sqlite:///:memory:"
    supabase_url: str = Field(default="", repr=False)
    supabase_key: str = Field(default="", repr=False)

    # Security
    admin_api_key: str = Field(default="", repr=False)
    session_secret_key: str = Field(default="", repr=False)
    max_resume_upload_bytes: int = Field(default=5_242_880, ge=1024, le=20_971_520)

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_postgres_scheme(cls, value: str) -> str:
        """Ensure SQLAlchemy uses psycopg v3 driver for postgres:// URLs."""
        if not value:
            return value
        if value.startswith("postgres://"):
            return value.replace("postgres://", "postgresql+psycopg://", 1)
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def active_database_url(self) -> str:
        if self.app_env == "test":
            return self.test_database_url
        return self.database_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
