"""Tests for database configuration, lifecycle and readiness."""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.db.session import DatabaseManager
from backend.app.main import create_app

FAKE_DATABASE_URL = "postgresql://test_user:fake_password@localhost/test_db"


def make_settings(**overrides):
    values = {
        "app_env": "testing",
        "database_url": None,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_database_configuration_optional():
    settings = make_settings()
    assert settings.database_url is None


def test_database_password_is_masked():
    settings = make_settings(
        database_url=FAKE_DATABASE_URL,
    )

    assert "fake_password" not in repr(settings)
    assert "fake_password" not in str(settings.database_url)


def test_database_manager_requires_url():
    with pytest.raises(
        ValueError,
        match="Database configuration is missing",
    ):
        DatabaseManager(make_settings())


def test_database_manager_rejects_invalid_driver():
    settings = make_settings(
        database_url="sqlite:///test.db",
    )

    with pytest.raises(
        ValueError,
        match="Invalid database configuration",
    ):
        DatabaseManager(settings)


def test_database_engine_configuration():
    settings = make_settings(
        database_url=FAKE_DATABASE_URL,
    )

    database = DatabaseManager(settings)

    try:
        assert database.engine.url.drivername == "postgresql+psycopg"
        assert database.engine.pool.size() == 5
        assert database.engine.hide_parameters is True
        assert database.engine.echo is False
    finally:
        database.dispose()


def test_database_ping_success():
    database = DatabaseManager(make_settings(database_url=FAKE_DATABASE_URL))

    try:
        with patch.object(database.engine, "connect") as connect:
            connection = connect.return_value.__enter__.return_value
            connection.execute.return_value.scalar_one.return_value = 1

            assert database.ping() is True
    finally:
        database.dispose()


def test_database_ping_failure():
    database = DatabaseManager(make_settings(database_url=FAKE_DATABASE_URL))

    try:
        with patch.object(
            database.engine,
            "connect",
            side_effect=RuntimeError("Connection unavailable"),
        ):
            assert database.ping() is False
    finally:
        database.dispose()


def test_readiness_without_database():
    application = create_app(make_settings())

    with TestClient(application) as client:
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "service": "twiggy-genie",
        "database": "not_configured",
    }


def test_readiness_with_available_database():
    application = create_app(make_settings())

    with TestClient(application) as client:
        database = MagicMock()
        database.ping.return_value = True
        application.state.db = database

        response = client.get("/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["database"] == "connected"


def test_readiness_with_unavailable_database():
    application = create_app(make_settings())

    with TestClient(application) as client:
        database = MagicMock()
        database.ping.return_value = False
        application.state.db = database

        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json()["database"] == "unavailable"


def test_health_independent_of_database():
    application = create_app(make_settings())

    with TestClient(application) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 503


def test_testing_mode_skips_database_initialization():
    settings = make_settings(
        database_url=FAKE_DATABASE_URL,
    )

    with patch("backend.app.main.DatabaseManager") as manager:
        application = create_app(settings)

        with TestClient(application):
            assert application.state.db is None

        manager.assert_not_called()


def test_database_lifecycle_initialization_and_disposal():
    settings = make_settings(
        app_env="development",
        database_url=FAKE_DATABASE_URL,
    )

    with patch("backend.app.main.DatabaseManager") as manager:
        database = manager.return_value
        application = create_app(settings)

        with TestClient(application):
            assert application.state.db is database
            manager.assert_called_once_with(settings)

        database.dispose.assert_called_once()
        assert application.state.db is None
