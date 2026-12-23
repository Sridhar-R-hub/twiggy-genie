"""Guarded live PostgreSQL authentication test fixtures."""

import os
import secrets
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.app.core.config import Settings
from backend.app.db.session import DatabaseManager
from backend.app.main import create_app
from backend.app.models import (
    Address,
    Cart,
    CartItem,
    Order,
    OrderConfirmation,
    OrderEvent,
    OrderItem,
    Profile,
    ProfileAllergen,
    User,
)
from backend.scripts.migrate_auth_test import (
    catalog_fingerprint,
    current_revision,
)
from backend.scripts.verify_auth_database import (
    AUTH_COMPATIBLE_REVISIONS,
    CART_COMPATIBLE_REVISIONS,
    ORDER_REVISION,
    get_test_database_url,
    verify_database,
)


@pytest.fixture(scope="session")
def auth_test_database() -> Iterator[DatabaseManager]:
    """Connect only to the approved authentication test branch."""

    if os.getenv("RUN_AUTH_POSTGRES_INTEGRATION") != "1":
        pytest.skip("Live PostgreSQL authentication tests are disabled.")

    database_url = get_test_database_url()

    verify_database()

    revision = current_revision(database_url)
    if revision not in AUTH_COMPATIBLE_REVISIONS:
        pytest.fail(
            "Authentication migration has not been applied.",
            pytrace=False,
        )

    models = (User, Profile, Address, ProfileAllergen)
    if revision in CART_COMPATIBLE_REVISIONS:
        models += (Cart, CartItem)
    if revision == ORDER_REVISION:
        models += (Order, OrderConfirmation, OrderItem, OrderEvent)

    settings = Settings(
        _env_file=None,
        app_env="testing",
        database_url=database_url,
        database_pool_size=5,
        database_max_overflow=2,
        database_connect_timeout=15,
        jwt_secret_key=secrets.token_urlsafe(48),
        access_token_expire_minutes=20,
        evaluation_endpoint_enabled=True,
    )

    database = DatabaseManager(settings)

    try:
        if not database.ping():
            pytest.fail(
                "Authentication test database is unavailable.",
                pytrace=False,
            )

        with database.session() as session:
            for model in models:
                count = session.scalar(select(func.count()).select_from(model))

                if count != 0:
                    pytest.fail(
                        "Authentication/cart test tables must be empty.",
                        pytrace=False,
                    )

        fingerprint_before = catalog_fingerprint(database_url)

        yield database

        assert current_revision(database_url) == revision, (
            "Revision changed during tests."
        )
        fingerprint_after = catalog_fingerprint(database_url)

        assert fingerprint_before == fingerprint_after, (
            "Catalog records changed during authentication tests."
        )

        with database.session() as session:
            for model in models:
                count = session.scalar(select(func.count()).select_from(model))

                assert count == 0, f"Test records remain in {model.__tablename__}."

    finally:
        database.dispose()


@pytest.fixture
def live_auth_client(
    auth_test_database: DatabaseManager,
) -> Iterator[TestClient]:
    """Use actual API routes with PostgreSQL-backed sessions."""

    settings = Settings(
        _env_file=None,
        app_env="testing",
        jwt_secret_key=secrets.token_urlsafe(48),
        access_token_expire_minutes=20,
        evaluation_endpoint_enabled=True,
    )

    application = create_app(settings)

    with TestClient(application) as client:
        application.state.db = auth_test_database

        try:
            yield client

        finally:
            # The session-scoped fixture owns the database pool.
            application.state.db = None
