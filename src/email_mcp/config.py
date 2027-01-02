"""Application configuration loaded from environment variables / .env."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Mailbox: real Gmail, or a fictional in-memory one that needs no Google setup
    email_provider: Literal["gmail", "demo"] = "gmail"

    # Google OAuth
    google_credentials_file: Path = Path("./credentials.json")
    google_token_file: Path = Path("./token.json")

    # LLM
    llm_provider: Literal["anthropic", "openai"] = "anthropic"
    llm_model: str = "claude-haiku-4-5-20251001"
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None

    # MCP server
    mcp_transport: Literal["stdio", "http"] = "stdio"
    mcp_http_port: int = 8000

    # Logging
    log_level: str = "INFO"
    log_file: str | None = None

    @field_validator("google_credentials_file", "google_token_file")
    @classmethod
    def _absolute(cls, v: Path) -> Path:
        return v.expanduser().resolve()
    
    @model_validator(mode="after")
    def _check_llm_key(self) -> Settings:
        if self.llm_provider == "anthropic" and not self.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic")
        if self.llm_provider == "openai" and not self.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required when LLM_PROVIDER=openai")
        return self

    @computed_field
    @property
    def llm_api_key(self) -> str | None:
        """Return the API key matching the selected provider."""
        keys = {
            "anthropic": self.anthropic_api_key,
            "openai": self.openai_api_key,
        }
        return keys.get(self.llm_provider)


settings = Settings()