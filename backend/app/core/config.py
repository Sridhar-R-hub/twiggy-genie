"""Validated environment-backed application settings."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
Environment = Literal["development", "testing", "production"]
LogLevel = Literal["CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"]


class Settings(BaseSettings):
    """Settings for the backend foundation; external services are optional."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = Field(default="Twiggy Genie", min_length=1, max_length=100)
    app_version: str = Field(default="0.1.0", pattern=r"^\d+\.\d+\.\d+$")
    app_env: Environment = "development"
    app_debug: bool = False
    host: str = Field(default="127.0.0.1", min_length=1)
    port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    log_level: LogLevel = "INFO"

    # Database configuration
    database_url: SecretStr | None = None
    database_pool_size: int = Field(default=5, ge=1, le=20)
    database_max_overflow: int = Field(default=5, ge=0, le=20)
    database_pool_timeout: int = Field(default=30, ge=1, le=120)
    database_pool_recycle: int = Field(default=300, ge=60)
    database_connect_timeout: int = Field(default=15, ge=1, le=60)

    # Authentication configuration. A key is required and strength-checked only
    # when a token is issued or verified; no secret is ever generated here.
    jwt_secret_key: SecretStr | None = None
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_issuer: str = Field(default="twiggy-genie", min_length=1, max_length=128)
    jwt_audience: str = Field(default="twiggy-genie-api", min_length=1, max_length=128)
    access_token_expire_minutes: int = Field(default=60, ge=1, le=1440)
    evaluation_endpoint_enabled: bool = True

    # Gemini is optional so REST and MCP remain usable without an AI key.
    ai_provider: Literal["gemini"] = "gemini"
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = Field(
        default=None,
        pattern=r"^(?:models/)?gemini-[A-Za-z0-9._-]{1,120}$",
        max_length=128,
    )
    mcp_max_tool_calls: int = Field(default=12, ge=1, le=20)
    genie_turn_timeout_seconds: int = Field(default=90, ge=15, le=180)
    # Per-process outbound model attempt limits in production only.
    public_model_calls_per_minute: int = Field(default=10, ge=1, le=120)
    public_model_calls_per_day: int = Field(default=60, ge=1, le=10000)

    # Explicit MCP transport allowlists (no wildcard or forwarded-host trust).
    mcp_enabled: bool = True
    mcp_allowed_hosts: list[str] = Field(
        default_factory=lambda: ["127.0.0.1:8000", "localhost:8000"]
    )
    mcp_allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # Simulated order policy. High-value threshold is rupees for compatibility
    # with .env.example and may only strengthen the mandatory INR 2000 limit.
    confirmation_expiry_seconds: int = Field(default=300, ge=1, le=900)
    high_value_order_threshold: int = Field(default=2000, ge=0, le=2000)
    order_simulation_enabled: bool = True
    evaluation_order_consent_enabled: bool = False

    @field_validator("app_name", "host")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        """Reject values that become empty after whitespace normalization."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("must not be empty")
        return normalized

    @field_validator("mcp_allowed_hosts")
    @classmethod
    def validate_mcp_hosts(cls, hosts: list[str]) -> list[str]:
        """Permit exact ASCII host[:port] authorities only."""
        if not hosts:
            raise ValueError("MCP requires at least one allowed host.")
        for host in hosts:
            try:
                parsed = urlsplit("//" + host)
                port = parsed.port
                hostname = parsed.hostname
            except ValueError as exc:
                raise ValueError("Invalid MCP host.") from exc
            if (
                not host.isascii()
                or not hostname
                or any(c.isspace() for c in host)
                or any(c in host for c in "*/@?#\\%")
                or parsed.netloc != host
                or parsed.path
                or parsed.username is not None
                or parsed.password is not None
                or port == 0
                or host.endswith(":")
            ):
                raise ValueError("MCP hosts must be exact host[:port] authorities.")
        return list(dict.fromkeys(hosts))

    @field_validator("mcp_allowed_origins")
    @classmethod
    def validate_mcp_origins(cls, origins: list[str]) -> list[str]:
        if any(not origin.isascii() or "*" in origin for origin in origins):
            raise ValueError("MCP origins must be explicit ASCII origins.")
        return cls.validate_cors_origins(origins)

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, origins: list[str]) -> list[str]:
        """Require explicit HTTP(S) origins without paths or credentials."""
        normalized_origins: list[str] = []
        for origin in origins:
            value = origin.strip()
            try:
                parsed = urlsplit(value)
                port = parsed.port
                hostname = parsed.hostname
            except ValueError as exc:
                raise ValueError(
                    "CORS origins must be explicit HTTP(S) origins"
                ) from exc
            if (
                value == "*"
                or parsed.scheme not in {"http", "https"}
                or not parsed.netloc
                or not hostname
                or any(character.isspace() for character in hostname)
                or (port is not None and port == 0)
                or parsed.netloc.endswith(":")
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path not in {"", "/"}
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("CORS origins must be explicit HTTP(S) origins")
            normalized_origins.append(value[:-1] if parsed.path == "/" else value)
        return normalized_origins


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings loaded from the project environment."""
    return Settings()
