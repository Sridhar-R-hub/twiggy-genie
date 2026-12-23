"""Verify authentication migration reversibility on the test branch."""

import os
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import make_url

from backend.app.core.config import get_settings
from backend.scripts.migrate_auth_test import (
    catalog_fingerprint,
    current_revision,
)
from backend.scripts.verify_auth_database import (
    AUTH_REVISION,
    CATALOG_REVISION,
    get_test_database_url,
    verify_database,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]

AUTH_TABLES = (
    "addresses",
    "profile_allergens",
    "profiles",
    "users",
)


def ensure_empty_auth_tables(database_url: str) -> None:
    """Refuse downgrade if any authentication records exist."""

    with psycopg.connect(
        database_url,
        connect_timeout=15,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")

            for table in AUTH_TABLES:
                cursor.execute(
                    sql.SQL("SELECT COUNT(*) FROM {}").format(
                        sql.Identifier("public", table)
                    )
                )

                row = cursor.fetchone()

                if row is None or row[0] != 0:
                    raise RuntimeError(f"Authentication table is not empty: {table}")

                print(f"[PASS] {table}: empty")


def run_migration(
    database_url: str,
    direction: str,
    revision: str,
) -> None:
    """Run Alembic only against the approved test database."""

    approved_url = get_test_database_url()

    if make_url(database_url) != make_url(approved_url):
        raise RuntimeError("Unapproved migration target.")

    allowed_operations = {
        ("downgrade", CATALOG_REVISION),
        ("upgrade", AUTH_REVISION),
    }

    if (direction, revision) not in allowed_operations:
        raise RuntimeError("Unsupported migration operation.")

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
            raise RuntimeError("Database target mismatch.")

        config = Config(str(config_path))

        if direction == "downgrade":
            if current_revision(database_url) != AUTH_REVISION:
                raise RuntimeError("Unexpected downgrade revision.")

            ensure_empty_auth_tables(database_url)

            command.downgrade(config, revision)

        else:
            if current_revision(database_url) != CATALOG_REVISION:
                raise RuntimeError("Unexpected upgrade revision.")

            command.upgrade(config, revision)

    finally:
        if previous_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_url

        get_settings.cache_clear()


def verify_fingerprint(
    database_url: str,
    expected: str,
) -> None:
    """Ensure all catalog rows remain unchanged."""

    actual = catalog_fingerprint(database_url)

    if actual != expected:
        raise RuntimeError("Catalog fingerprint mismatch.")

    print(f"[PASS] Catalog fingerprint: {actual}")


def main() -> int:
    """Downgrade and reapply the authentication migration."""

    try:
        database_url = get_test_database_url()

        verify_database()

        if current_revision(database_url) != AUTH_REVISION:
            raise RuntimeError("Authentication migration must be applied first.")

        print("\n--- Authentication table safety check ---")

        ensure_empty_auth_tables(database_url)

        original_fingerprint = catalog_fingerprint(database_url)

        print("\n--- Migration reversibility plan ---")
        print("Target: isolated authentication test database")
        print(f"Current revision: {AUTH_REVISION}")
        print(f"Downgrade revision: {CATALOG_REVISION}")
        print(f"Restore revision: {AUTH_REVISION}")
        print(f"Catalog fingerprint: {original_fingerprint}")
        print("Four empty authentication tables will be dropped.")
        print("The authentication schema will then be recreated.")
        print("The production database will not be targeted.")

        confirmation = input("\nType VERIFY-AUTH-REVERSIBILITY to continue: ").strip()

        if confirmation != "VERIFY-AUTH-REVERSIBILITY":
            print("[CANCELLED] No migration executed.")
            return 1

        verify_fingerprint(
            database_url,
            original_fingerprint,
        )

        print("\n--- Step 1: Downgrade authentication schema ---")

        run_migration(
            database_url,
            "downgrade",
            CATALOG_REVISION,
        )

        if current_revision(database_url) != CATALOG_REVISION:
            raise RuntimeError("Downgrade revision verification failed.")

        verify_database()

        verify_fingerprint(
            database_url,
            original_fingerprint,
        )

        print("[PASS] Authentication downgrade completed.")

        print("\n--- Step 2: Restore authentication schema ---")

        run_migration(
            database_url,
            "upgrade",
            AUTH_REVISION,
        )

        if current_revision(database_url) != AUTH_REVISION:
            raise RuntimeError("Upgrade revision verification failed.")

        verify_database()

        verify_fingerprint(
            database_url,
            original_fingerprint,
        )

        ensure_empty_auth_tables(database_url)

        print("[PASS] Authentication schema restored.")

        print("\n[SUCCESS] Authentication migration reversibility verified.")

        return 0

    except RuntimeError as exc:
        print(f"[FAILED] {exc}")

    except Exception as exc:
        print(f"[FAILED] Migration verification encountered {type(exc).__name__}.")

    print(
        "Inspect the test database revision before retrying. "
        "Do not execute a production migration."
    )

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
