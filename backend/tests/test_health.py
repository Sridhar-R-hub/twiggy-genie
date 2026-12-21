"""Tests for the public liveness endpoint and application factory."""

import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.main import create_app


def test_health_returns_expected_status_and_payload(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "twiggy-genie",
        "version": "0.1.0",
    }


def test_application_factory_creates_working_application() -> None:
    settings = Settings(_env_file=None, app_env="testing", app_version="1.2.3")
    with TestClient(create_app(settings)) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["version"] == "1.2.3"


def test_openapi_schema_is_available_in_development() -> None:
    settings = Settings(_env_file=None, app_env="development")
    with TestClient(create_app(settings)) as client:
        response = client.get("/openapi.json")

    assert response.status_code == 200
    assert response.json()["info"]["version"] == "0.1.0"


def test_invalid_route_returns_not_found(client: TestClient) -> None:
    response = client.get("/not-a-route")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "http_error", "message": "Not Found"}}


def test_configured_cors_origin_is_allowed(client: TestClient) -> None:
    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_request_validation_is_actionable_without_echoing_input(
    client: TestClient,
) -> None:
    application = client.app

    @application.get("/test-validation")
    async def validate_count(count: int) -> dict[str, int]:
        return {"count": count}

    response = client.get("/test-validation", params={"count": "sensitive-input"})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"][0]["location"] == ["query", "count"]
    assert error["details"][0]["type"] == "int_parsing"
    assert error["details"][0]["message"]
    assert "sensitive-input" not in response.text


def test_unexpected_error_is_sanitized_even_when_debug_requested(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    settings = Settings(_env_file=None, app_env="testing", app_debug=True)
    application = create_app(settings)

    @application.get("/test-error")
    async def raise_test_error() -> None:
        raise RuntimeError("sensitive internal detail")

    with TestClient(application, raise_server_exceptions=False) as test_client:
        response = test_client.get("/test-error")

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected error occurred.",
        }
    }
    assert "sensitive internal detail" not in response.text
    assert "Traceback" not in response.text
    assert "sensitive internal detail" not in caplog.text
    assert any("type=RuntimeError" in record.getMessage() for record in caplog.records)


def test_application_lifespan_logs_startup_and_shutdown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    with TestClient(create_app(Settings(_env_file=None, app_env="testing"))):
        assert "Application starting" in caplog.text

    assert "Application shutting down" in caplog.text
