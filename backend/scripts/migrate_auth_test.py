"""Guarded authentication migration for the isolated Neon test branch."""

import hashlib
import os
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from backend.app.core.config import get_settings
from backend.scripts.verify_auth_database import (
    AUTH_REVISION,
    CATALOG_REVISION,
    EXPECTED_COUNTS,
    PROJECT_ROOT,
    get_test_database_url,
    verify_database,
)

AUTH_TABLES = (
    "users",
    "profiles",
    "addresses",
    "profile_allergens",
)


def catalog_fingerprint(database_url: str) -> str:
    """Calculate a deterministic fingerprint of all catalog rows."""

    digest = hashlib.sha256()

    with psycopg.connect(
        database_url,
        connect_timeout=15,
    ) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")

        for table in sorted(EXPECTED_COUNTS):
            digest.update(table.encode("utf-8"))

            query = psycopg.sql.SQL(
                """
                SELECT to_jsonb(t)::text
                FROM {} AS t
                ORDER BY to_jsonb(t)::text COLLATE "C"
                """
            ).format(psycopg.sql.Identifier("public", table))

            for row in connection.execute(query):
                data = row[0].encode("utf-8")

                digest.update(len(data).to_bytes(8, "big"))
                digest.update(data)

    return digest.hexdigest()


def current_revision(database_url: str) -> str:
    """Read the current database migration revision."""

    with psycopg.connect(
        database_url,
        connect_timeout=15,
    ) as connection:
        connection.execute("SET TRANSACTION READ ONLY")

        rows = connection.execute("SELECT version_num FROM alembic_version").fetchall()

        if len(rows) != 1:
            raise RuntimeError("Unexpected migration state.")

        return rows[0][0]


def verify_empty_auth_tables(database_url: str) -> None:
    """Ensure newly created authentication tables are empty."""

    with psycopg.connect(
        database_url,
        connect_timeout=15,
    ) as connection:
        connection.execute("SET TRANSACTION READ ONLY")

        for table in AUTH_TABLES:
            query = psycopg.sql.SQL("SELECT COUNT(*) FROM {}").format(
                psycopg.sql.Identifier("public", table)
            )

            count = connection.execute(query).fetchone()[0]

            if count != 0:
                raise RuntimeError(f"Unexpected records in {table}.")

            print(f"[PASS] {table}: {count} records")


def run_alembic(database_url: str) -> None:
    """Apply the exact authentication revision to the test database."""

    config_path = Path(PROJECT_ROOT) / "alembic.ini"

    if not config_path.is_file():
        raise RuntimeError("Alembic configuration is missing.")

    config = Config(str(config_path))

    previous_url = os.environ.get("DATABASE_URL")

    try:
        os.environ["DATABASE_URL"] = database_url

        get_settings.cache_clear()

        settings = get_settings()

        if settings.database_url is None:
            raise RuntimeError("Migration database URL is missing.")

        configured_url = make_url(settings.database_url.get_secret_value())

        expected_url = make_url(database_url)

        if configured_url != expected_url:
            raise RuntimeError("Migration target mismatch.")

        command.upgrade(config, AUTH_REVISION)

    finally:
        if previous_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_url

        get_settings.cache_clear()


def main() -> int:
    """Validate, approve, migrate and verify the test database."""

    try:
        database_url = get_test_database_url()

        print("=== AUTHENTICATION TEST MIGRATION ===")
        print("Target: isolated authentication test branch")

        print("\n--- Pre-migration verification ---")
        verify_database()

        revision = current_revision(database_url)

        if revision != CATALOG_REVISION:
            raise RuntimeError("Migration requires the original catalog revision.")

        before = catalog_fingerprint(database_url)

        print(f"\nCatalog fingerprint before: {before}")

        print("\nMigration plan:")
        print(f"From: {CATALOG_REVISION}")
        print(f"To:   {AUTH_REVISION}")

        print("\nTables to create:")

        for table in AUTH_TABLES:
            print(f"  - {table}")

        approval = input("\nType MIGRATE-AUTH-TEST to continue: ").strip()

        if approval != "MIGRATE-AUTH-TEST":
            print("[CANCELLED] No migration executed.")
            return 1

        if current_revision(database_url) != CATALOG_REVISION:
            raise RuntimeError("Database revision changed before migration.")

        if catalog_fingerprint(database_url) != before:
            raise RuntimeError("Catalog changed before migration.")

        print("\n--- Applying authentication migration ---")

        run_alembic(database_url)

        print("\n--- Post-migration verification ---")

        verify_database()

        if current_revision(database_url) != AUTH_REVISION:
            raise RuntimeError("Authentication revision was not applied.")

        after = catalog_fingerprint(database_url)

        print(f"\nCatalog fingerprint after: {after}")

        if before != after:
            raise RuntimeError("Catalog data changed during migration.")

        print("[PASS] All catalog rows remain unchanged.")

        verify_empty_auth_tables(database_url)

        print("\n[SUCCESS] Authentication test migration completed.")
        print("[SUCCESS] Production database was not targeted.")

        return 0

    except RuntimeError as error:
        print(f"\n[ERROR] {error}")
        return 1

    except Exception as error:
        print(f"\n[ERROR] Migration failed: {type(error).__name__}")
        print("Inspect the database revision before retrying.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
