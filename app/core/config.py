"""Immutable application and PostgreSQL configuration."""

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TESTING = "testing"
    STAGING = "staging"
    PRODUCTION = "production"


class AppSettings(BaseModel):
    """Application identity, runtime mode and logging."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = (
        "Tomato Live"
    )
    environment: Environment = Environment.DEVELOPMENT
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def check_production_debug(self) -> Self:
        if self.environment is Environment.PRODUCTION and self.debug:
            raise ValueError("Debug mode is forbidden in production")
        return self


class DatabaseSettings(BaseModel):
    """PostgreSQL connection and pool limits."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    url: SecretStr
    pool_size: int = Field(default=5, gt=0)
    max_overflow: int = Field(default=5, ge=0)
    pool_timeout: int = Field(
        default=30, gt=0, description="Pool checkout timeout in seconds"
    )

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        try:
            url = make_url(raw)
            parts = urlsplit(raw)
            port = parts.port
        except ArgumentError, ValueError:
            raise ValueError("Invalid PostgreSQL URL") from None

        if url.drivername != "postgresql+psycopg":
            raise ValueError("Expected the postgresql+psycopg driver")
        if not url.host or not url.database or not url.database.strip():
            raise ValueError("A database host and name are required")
        if port == 0 or port != url.port or parts.netloc.endswith(":"):
            raise ValueError("Invalid database port")
        if any(char.isspace() for char in raw) or "#" in raw or "@" in url.host:
            raise ValueError("Invalid PostgreSQL URL")
        return value


class AuthSettings(BaseModel):
    """Authentication and access token configuration."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True,
    )

    secret_key: SecretStr
    algorithm: Literal["HS256"] = "HS256"

    access_token_expire_minutes: int = Field(
        default=30,
        ge=1,
        le=60,
    )

    issuer: str = "tomato-live"
    audience: str = "tomato-live-api"

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key(cls, value: SecretStr) -> SecretStr:
        """Require a sufficiently long signing secret."""
        if len(value.get_secret_value().encode("utf-8")) < 32:
            raise ValueError("JWT secret key must contain at least 32 bytes")

        return value


class Settings(BaseSettings):
    """Read nested settings from the environment and project dotenv file."""

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
    )

    app: AppSettings = Field(default_factory=AppSettings)
    database: DatabaseSettings
    auth: AuthSettings

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings on first use in this process."""
    return Settings()
