"""Live PostgreSQL authentication infrastructure verification."""

from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from backend.app.db.session import DatabaseManager
from backend.app.models import (
    Address,
    Profile,
    ProfileAllergen,
    User,
)


def test_live_database_is_postgresql(
    auth_test_database: DatabaseManager,
) -> None:
    """Ensure tests use PostgreSQL rather than SQLite."""

    assert auth_test_database.engine.dialect.name == "postgresql"

    with auth_test_database.session() as session:
        database_name = session.execute(text("SELECT current_database()")).scalar_one()

        assert database_name == "neondb"


def test_live_session_matches_production(
    auth_test_database: DatabaseManager,
) -> None:
    """Verify production-equivalent session settings."""

    with auth_test_database.session() as session:
        assert session.autoflush is False
        assert session.expire_on_commit is False


def test_live_application_health(
    live_auth_client: TestClient,
) -> None:
    """Verify the actual FastAPI application is running."""

    response = live_auth_client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_live_database_readiness(
    live_auth_client: TestClient,
) -> None:
    """Verify the application can access PostgreSQL."""

    response = live_auth_client.get("/ready")

    assert response.status_code == 200


def test_live_protected_routes_require_authentication(
    live_auth_client: TestClient,
) -> None:
    """Verify authentication is required for private endpoints."""

    for endpoint in (
        "/api/auth/me",
        "/api/profile",
        "/api/addresses",
    ):
        response = live_auth_client.get(endpoint)

        assert response.status_code == 401
        assert response.headers.get("WWW-Authenticate") == "Bearer"


def test_live_authentication_tables_are_empty(
    auth_test_database: DatabaseManager,
) -> None:
    """Verify the initial authentication database state."""

    with auth_test_database.session() as session:
        for model in (
            User,
            Profile,
            Address,
            ProfileAllergen,
        ):
            count = session.scalar(select(func.count()).select_from(model))

            assert count == 0
