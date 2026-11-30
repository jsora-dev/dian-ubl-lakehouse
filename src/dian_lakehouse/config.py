"""Typed environment and runtime configuration for dian-ubl-lakehouse."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

_ENV_EXAMPLE_PLACEHOLDER = "your_optional_token_here"


class Settings(BaseSettings):
    """Application settings loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    socrata_app_token: SecretStr | None = Field(
        default=None,
        description="Optional Socrata App Token for datos.gov.co TRM requests.",
    )
    duckdb_path: Path = Field(
        default=Path("data/processed/lakehouse.duckdb"),
        description="Local filesystem path for the embedded DuckDB analytical file.",
    )
    raw_xml_dir: Path = Field(
        default=Path("data/raw/ubl_xml"),
        description="Local directory where synthetic raw UBL 2.1 XML files are written.",
    )
    trm_api_url: str = Field(
        default="https://www.datos.gov.co/resource/32sa-8pi3.json",
        description="Official Datos Abiertos Colombia Socrata JSON endpoint for TRM.",
    )
    synthetic_seed: int = Field(
        default=2025,
        description="Default deterministic seed for synthetic UBL 2.1 batch generation.",
    )
    log_level: LogLevel = Field(
        default="INFO",
        description="Minimum structured logging severity level.",
    )

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    def effective_socrata_token(self) -> str | None:
        """Return usable Socrata App Token, ignoring blanks and .env.example placeholders."""
        if self.socrata_app_token is None:
            return None
        candidate = self.socrata_app_token.get_secret_value().strip()
        if not candidate or candidate == _ENV_EXAMPLE_PLACEHOLDER:
            return None
        return candidate


def load_settings() -> Settings:
    """Instantiate validated application settings from current environment."""
    return Settings()
