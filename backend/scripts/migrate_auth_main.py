"""Guarded authentication migration for the main database."""

import os
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import make_url

from backend.app.core.config import get_settings
from backend.scripts.migrate_auth_test import catalog_fingerprint
from backend.scripts.verify_auth_database import (
    AUTH_REVISION,
    CATALOG_REVISION,
)
from backend.scripts.verify_auth_main import (
    AUTH_TABLES,
    EXPECTED_HOST,
    get_main_database_url,
    verify_main_database,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]

VERIFIED_CATALOG_FINGERPRINT = (
    "30aa4a334537c2260775c41add876c594a52deb8a2bca415b6acda1bc9edf925"
)


def verify_catalog_fingerprint(database_url: str) -> None:
    """Require the exact previously verified catalog contents."""

    fingerprint = catalog_fingerprint(database_url)

    if fingerprint != VERIFIED_CATALOG_FINGERPRINT:
        raise RuntimeError("Catalog fingerprint differs from the verified baseline.")

    print(f"[PASS] Catalog fingerprint: {fingerprint}")


def verify_empty_auth_tables(database_url: str) -> None:
    """Verify that the newly created authentication tables are empty."""

    with psycopg.connect(
        database_url,
        connect_timeout=15,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")

            for table in sorted(AUTH_TABLES):
                cursor.execute(
                    sql.SQL("SELECT COUNT(*) FROM {}").format(
                        sql.Identifier("public", table)
                    )
                )

                row = cursor.fetchone()

                if row != (0,):
                    raise RuntimeError(f"Unexpected records in {table}.")

                print(f"[PASS] {table}: 0 records")


def execute_migration(database_url: str) -> None:
    """Apply only the approved authentication migration."""

    approved_url = get_main_database_url()

    if make_url(database_url) != make_url(approved_url):
        raise RuntimeError("Unapproved migration target.")

    config_path = PROJECT_ROOT / "alembic.ini"

    if not config_path.is_file():
        raise RuntimeError("Alembic configuration is missing.")

    previous_url = os.environ.get("DATABASE_URL")

    try:
        os.environ["DATABASE_URL"] = database_url
        get_settings.cache_clear()

        settings = get_settings()

        if settings.database_url is None:
            raise RuntimeError("Database configuration is missing.")

        configured_url = make_url(settings.database_url.get_secret_value())

        if configured_url != make_url(approved_url):
            raise RuntimeError("Main database configuration mismatch.")

        if configured_url.host != EXPECTED_HOST:
            raise RuntimeError("Unexpected main database endpoint.")

        config = Config(str(config_path))

        print("\n--- Applying authentication migration ---")

        command.upgrade(config, AUTH_REVISION)

        print("[PASS] Authentication migration executed.")

        print("\n--- Schema drift verification ---")

        command.check(config)

        print("[PASS] No schema drift detected.")

    finally:
        if previous_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_url

        get_settings.cache_clear()


def main() -> int:
    """Perform preflight, approval, migration and verification."""

    try:
        database_url = get_main_database_url()

        print("--- Main database migration preflight ---")

        revision = verify_main_database(database_url)

        if revision != CATALOG_REVISION:
            raise RuntimeError("Main database is not at the expected catalog revision.")

        verify_catalog_fingerprint(database_url)

        print("\n--- Main database migration plan ---")
        print(f"Target: {EXPECTED_HOST}")
        print("Database: neondb")
        print(f"Current revision: {CATALOG_REVISION}")
        print(f"Target revision: {AUTH_REVISION}")

        print("\nTables to create:")

        for table in sorted(AUTH_TABLES):
            print(f"  - {table}")

        print("\nExisting catalog tables will be preserved.")
        print("Expected catalog records: 6261")
        print("No downgrade will be performed.")

        confirmation = input("\nType MIGRATE-AUTH-MAIN to approve: ").strip()

        if confirmation != "MIGRATE-AUTH-MAIN":
            print("[CANCELLED] No migration executed.")
            return 1

        print("\n--- Final pre-migration verification ---")

        revision = verify_main_database(database_url)

        if revision != CATALOG_REVISION:
            raise RuntimeError("Database revision changed before migration.")

        verify_catalog_fingerprint(database_url)

        execute_migration(database_url)

        print("\n--- Post-migration verification ---")

        revision = verify_main_database(database_url)

        if revision != AUTH_REVISION:
            raise RuntimeError("Authentication revision verification failed.")

        verify_catalog_fingerprint(database_url)

        verify_empty_auth_tables(database_url)

        print("\n[SUCCESS] Main authentication migration completed.")

        print("[PASS] All catalog records preserved.")
        print("[PASS] Authentication schema created.")
        print("[PASS] Schema drift verification completed.")
        print("[PASS] Authentication tables are empty.")

        return 0

    except RuntimeError as exc:
        print(f"[FAILED] {exc}")

    except Exception as exc:
        print(f"[FAILED] Main migration encountered {type(exc).__name__}.")

    print("Inspect the current database revision before retrying.")

    print("Do not automatically downgrade the main database.")

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
