"""Shared, external-service-free test fixtures."""

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.models import (
    Address,
    Profile,
    ProfileAllergen,
    User,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_for_sqlite(_element, _compiler, **_kw) -> str:
    return "JSON"


@pytest.fixture
def test_settings() -> Settings:
    """Return deterministic settings that do not read a developer .env file."""
    return Settings(_env_file=None, app_env="testing")


@pytest.fixture
def client(test_settings: Settings) -> Iterator[TestClient]:
    """Provide a client with application lifespan hooks enabled."""
    with TestClient(create_app(test_settings)) as test_client:
        yield test_client


@pytest.fixture
def auth_client() -> Iterator[tuple[TestClient, sessionmaker]]:
    """Use isolated in-memory SQLite for auth/API tests, with no external service."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    tables = [
        User.__table__,
        Profile.__table__,
        ProfileAllergen.__table__,
        Address.__table__,
    ]
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE allergens (id TEXT PRIMARY KEY)")
        connection.exec_driver_sql(
            "CREATE TABLE restaurants (id TEXT PRIMARY KEY, city TEXT NOT NULL)"
        )
        connection.exec_driver_sql(
            "INSERT INTO restaurants (id, city) VALUES ('R001', 'Bengaluru')"
        )
        connection.exec_driver_sql(
            "INSERT INTO allergens (id) VALUES "
            "('dairy'), ('gluten'), ('soy'), ('peanut'), "
            "('tree_nut'), ('egg'), ('shellfish')"
        )
    User.metadata.create_all(engine, tables=tables)
    session_factory = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )
    settings = Settings(
        _env_file=None,
        app_env="testing",
        jwt_secret_key="test-only-secret-key-with-at-least-32-bytes",
        access_token_expire_minutes=20,
    )
    application = create_app(settings)
    database = SimpleNamespace(session_factory=session_factory, dispose=engine.dispose)

    with TestClient(application) as test_client:
        # Test-mode lifespan intentionally avoids initializing a configured DB.
        application.state.db = database
        yield test_client, session_factory
    engine.dispose()
