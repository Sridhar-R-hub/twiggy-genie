"""Tests for validated environment-backed settings."""

import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings


def test_configuration_defaults_are_valid_without_external_services(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "APP_NAME",
        "APP_VERSION",
        "APP_ENV",
        "APP_DEBUG",
        "HOST",
        "PORT",
        "CORS_ORIGINS",
        "LOG_LEVEL",
        "JWT_SECRET_KEY",
        "JWT_ALGORITHM",
        "JWT_ISSUER",
        "JWT_AUDIENCE",
        "ACCESS_TOKEN_EXPIRE_MINUTES",
        "EVALUATION_ENDPOINT_ENABLED",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings(_env_file=None)

    assert settings.app_name == "Twiggy Genie"
    assert settings.app_version == "0.1.0"
    assert settings.app_env == "development"
    assert settings.app_debug is False
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000
    assert settings.cors_origins == ["http://localhost:3000"]
    assert settings.log_level == "INFO"


def test_environment_overrides_are_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_NAME", "Twiggy Test")
    monkeypatch.setenv("APP_ENV", "testing")
    monkeypatch.setenv("APP_DEBUG", "true")
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "8123")
    monkeypatch.setenv("CORS_ORIGINS", '["https://client.example"]')
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    settings = Settings(_env_file=None)

    assert settings.app_name == "Twiggy Test"
    assert settings.app_env == "testing"
    assert settings.app_debug is True
    assert settings.host == "0.0.0.0"
    assert settings.port == 8123
    assert settings.cors_origins == ["https://client.example"]
    assert settings.log_level == "DEBUG"


@pytest.mark.parametrize(
    "overrides",
    [
        {"port": 0},
        {"port": 65536},
        {"app_env": "staging"},
        {"log_level": "TRACE"},
        {"cors_origins": ["*"]},
        {"cors_origins": ["https://client.example/path"]},
        {"cors_origins": ["https://client.example:99999"]},
        {"cors_origins": ["https://:8080"]},
        {"cors_origins": ["https://client.example:not-a-port"]},
        {"cors_origins": ["https://client.example:"]},
    ],
)
def test_invalid_configuration_is_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)


def test_invalid_environment_override_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PORT", "70000")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)
