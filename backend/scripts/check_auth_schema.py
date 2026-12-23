"""Verify authentication schema drift on the isolated test database."""

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from backend.app.core.config import get_settings
from backend.scripts.migrate_auth_test import (
    catalog_fingerprint,
    current_revision,
)
from backend.scripts.verify_auth_database import (
    AUTH_REVISION,
    get_test_database_url,
    verify_database,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def check_schema(database_url: str) -> None:
    """Compare the migrated database with SQLAlchemy metadata."""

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

        expected_url = make_url(database_url)

        if configured_url != expected_url:
            raise RuntimeError("Database configuration does not match test target.")

        config = Config(str(config_path))

        print("\n--- Alembic schema drift verification ---")

        command.check(config)

        print("[PASS] SQLAlchemy metadata matches database schema.")

    finally:
        if previous_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_url

        get_settings.cache_clear()


def main() -> int:
    """Execute guarded schema and catalog integrity verification."""

    try:
        database_url = get_test_database_url()

        verify_database()

        revision_before = current_revision(database_url)

        if revision_before != AUTH_REVISION:
            raise RuntimeError("Unexpected authentication migration revision.")

        fingerprint_before = catalog_fingerprint(database_url)

        print("\n--- Pre-verification state ---")
        print(f"Migration revision: {revision_before}")
        print(f"Catalog fingerprint: {fingerprint_before}")

        check_schema(database_url)

        revision_after = current_revision(database_url)
        fingerprint_after = catalog_fingerprint(database_url)

        if revision_before != revision_after:
            raise RuntimeError("Database migration revision changed unexpectedly.")

        if fingerprint_before != fingerprint_after:
            raise RuntimeError("Catalog records changed unexpectedly.")

        print("\n--- Post-verification state ---")
        print(f"Migration revision: {revision_after}")
        print(f"Catalog fingerprint: {fingerprint_after}")

        print("[PASS] Migration revision unchanged.")
        print("[PASS] Catalog fingerprint unchanged.")

        verify_database()

        print("\n[SUCCESS] Authentication schema verification completed.")

        return 0

    except RuntimeError as exc:
        print(f"[FAILED] {exc}")
        return 1

    except Exception as exc:
        print(f"[FAILED] Schema verification encountered {type(exc).__name__}.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
