"""Shared, external-service-free test fixtures."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    """Return deterministic settings that do not read a developer .env file."""
    return Settings(_env_file=None, app_env="testing")


@pytest.fixture
def client(test_settings: Settings) -> Iterator[TestClient]:
    """Provide a client with application lifespan hooks enabled."""
    with TestClient(create_app(test_settings)) as test_client:
        yield test_client
