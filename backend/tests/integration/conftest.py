"""Isolated PostgreSQL integration test configuration."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from dotenv import dotenv_values
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.pool import NullPool

from backend.scripts.migration_test import (
    EXPECTED_TEST_ENDPOINT,
    endpoint_name,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]

REQUIRED_TABLES = {
    "alembic_version",
    "ingestion_batches",
    "restaurants",
    "dishes",
    "allergens",
    "dish_allergens",
}

EXPECTED_REVISION = "0e6e4822aea2"


@pytest.fixture(scope="session")
def integration_engine():
    """Connect exclusively to the approved test database."""

    if os.getenv("RUN_POSTGRES_INTEGRATION") != "1":
        pytest.skip("Live PostgreSQL integration tests are disabled.")

    test_config = dotenv_values(PROJECT_ROOT / ".env.migration-test")
    production_config = dotenv_values(PROJECT_ROOT / ".env")

    test_url = test_config.get("DATABASE_URL")
    production_url = production_config.get("DATABASE_URL")

    if not test_url or not production_url:
        pytest.fail("Required database configuration is missing.")

    try:
        test = make_url(test_url)
        production = make_url(production_url)
    except Exception:
        pytest.fail("Invalid database configuration.", pytrace=False)

    test_endpoint = endpoint_name(test.host)
    production_endpoint = endpoint_name(production.host)

    if not production_endpoint:
        pytest.fail("Production endpoint is missing.")

    if test_endpoint == production_endpoint:
        pytest.fail("Test database matches production.")

    if test_endpoint != EXPECTED_TEST_ENDPOINT:
        pytest.fail("Unexpected test database endpoint.")

    if not test.host or not test.host.endswith(".aws.neon.tech"):
        pytest.fail("Unexpected database hostname.")

    if "-pooler" in test.host:
        pytest.fail("Direct database connection required.")

    if test.database != "neondb":
        pytest.fail("Unexpected database name.")

    if test.drivername not in {
        "postgresql",
        "postgres",
        "postgresql+psycopg",
    }:
        pytest.fail("Unsupported database driver.")

    engine = create_engine(
        test.set(drivername="postgresql+psycopg"),
        poolclass=NullPool,
        connect_args={"connect_timeout": 15},
        echo=False,
        hide_parameters=True,
    )

    try:
        with engine.connect() as connection:
            database = connection.execute(
                text("SELECT current_database()")
            ).scalar_one()

            if database != "neondb":
                pytest.fail("Connected to unexpected database.")

            tables = set(inspect(connection).get_table_names(schema="public"))

            if tables != REQUIRED_TABLES:
                pytest.fail("Unexpected test database schema.")

            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()

            if revision != EXPECTED_REVISION:
                pytest.fail("Unexpected database migration revision.")

        yield engine

    finally:
        engine.dispose()


@pytest.fixture
def db_connection(
    integration_engine,
) -> Iterator[Connection]:
    """Roll back every test to prevent persistent test records."""

    with integration_engine.connect() as connection:
        transaction = connection.begin()

        try:
            yield connection

        finally:
            if transaction.is_active:
                transaction.rollback()
