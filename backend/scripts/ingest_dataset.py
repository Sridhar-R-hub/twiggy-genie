"""Safely prepare, import and verify the official catalog."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from backend.app.core.config import Settings
from backend.app.datasets.ingestion import (
    expected_counts,
    ingest_catalog,
    validate_manifest,
    verify_catalog,
)
from backend.app.datasets.preparation import prepare_dataset
from backend.app.db.session import DatabaseManager
from backend.app.models import IngestionBatch

PROJECT_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_REVISION = "0e6e4822aea2"

EXPECTED_MAIN_HOST = "ep-aged-hill-bih7wkh2.c-5.ap-southeast-1.aws.neon.tech"

EXPECTED_TEST_HOST = "ep-cool-firefly-bic8u48o.c-5.ap-southeast-1.aws.neon.tech"

EXPECTED_MAIN_POOLED_HOST = (
    "ep-aged-hill-bih7wkh2-pooler.c-5.ap-southeast-1.aws.neon.tech"
)

ALLOWED_CONNECTION_OPTIONS = frozenset(
    {
        "sslmode",
        "channel_binding",
    }
)

EXPECTED_DATABASE = "neondb"


class IngestionCLIError(RuntimeError):
    """Unsafe or invalid ingestion command."""


def read_database_url(filename: str) -> str:
    """Read a local connection string without displaying it."""
    path = PROJECT_ROOT / filename

    if not path.is_file():
        raise IngestionCLIError(f"Required configuration file is missing: {filename}")

    value = dotenv_values(
        path,
        interpolate=False,
    ).get("DATABASE_URL")

    if not value:
        raise IngestionCLIError(f"DATABASE_URL is missing from {filename}.")

    return value


def create_database(target: str) -> DatabaseManager:
    """Validate the complete connection target before connecting."""

    if target not in {"test", "main"}:
        raise IngestionCLIError("Unsupported database target.")

    filename = ".env.migration-test" if target == "test" else ".env.migration"

    expected_host = EXPECTED_TEST_HOST if target == "test" else EXPECTED_MAIN_HOST

    raw_url = read_database_url(filename)

    url = make_url(raw_url)

    application_url = make_url(read_database_url(".env"))

    allowed_drivers = {
        "postgres",
        "postgresql",
        "postgresql+psycopg",
    }

    if (
        url.drivername not in allowed_drivers
        or application_url.drivername not in allowed_drivers
    ):
        raise IngestionCLIError("PostgreSQL connection is required.")

    if not url.host or not application_url.host:
        raise IngestionCLIError("Database hostname is missing.")

    if application_url.host not in {
        EXPECTED_MAIN_HOST,
        EXPECTED_MAIN_POOLED_HOST,
    }:
        raise IngestionCLIError("Application database endpoint is unexpected.")

    if url.host != expected_host:
        raise IngestionCLIError("Selected database endpoint does not match target.")

    if (
        url.database != EXPECTED_DATABASE
        or application_url.database != EXPECTED_DATABASE
    ):
        raise IngestionCLIError("Unexpected database name.")

    for connection_url in (url, application_url):
        if connection_url.port not in {
            None,
            5432,
        }:
            raise IngestionCLIError("Unexpected database port.")

        if not set(connection_url.query).issubset(ALLOWED_CONNECTION_OPTIONS):
            raise IngestionCLIError("Unsupported connection URL options.")

        if connection_url.query.get("sslmode") not in {
            "require",
            "verify-ca",
            "verify-full",
        }:
            raise IngestionCLIError("SSL must be enabled.")

        if connection_url.query.get("channel_binding") not in {
            None,
            "require",
            "prefer",
        }:
            raise IngestionCLIError("Invalid channel binding option.")

        if not connection_url.username or not connection_url.password:
            raise IngestionCLIError("Database credentials are missing.")

    settings = Settings(
        _env_file=None,
        database_url=raw_url,
        database_pool_size=1,
        database_max_overflow=0,
        database_connect_timeout=15,
    )

    return DatabaseManager(settings)


def verify_database_revision(
    database: DatabaseManager,
) -> None:
    """Reject databases with an unexpected schema revision."""
    with database.session() as session:
        name = session.execute(text("SELECT current_database()")).scalar_one()

        if name != EXPECTED_DATABASE:
            raise IngestionCLIError("Connected database name is unexpected.")

        revisions = (
            session.execute(text("SELECT version_num FROM alembic_version"))
            .scalars()
            .all()
        )

        if revisions != [EXPECTED_REVISION]:
            raise IngestionCLIError("Database migration revision is unexpected.")


def build_parser() -> argparse.ArgumentParser:
    """Create the ingestion command-line interface."""
    parser = argparse.ArgumentParser(description="Twiggy Genie catalog ingestion")

    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=None,
        help="Explicit source dataset directory.",
    )

    parser.add_argument(
        "--target",
        choices=("test", "main"),
        default=None,
        help="Explicit database target.",
    )

    modes = parser.add_mutually_exclusive_group()

    modes.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate without database access.",
    )

    modes.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify existing catalog records.",
    )

    return parser


def main() -> int:
    """Execute the requested ingestion operation."""
    parser = build_parser()
    args = parser.parse_args()

    if args.dry_run and args.target is not None:
        parser.error("--dry-run must not specify a database target.")

    if not args.dry_run and args.target is None:
        parser.error("Specify --dry-run or an explicit --target.")

    database = None

    try:
        print("[INFO] Preparing dataset snapshot.")

        prepared = prepare_dataset(args.dataset_dir)

        validate_manifest(prepared)

        counts = expected_counts(prepared)

        print(
            "Manifest hash:",
            prepared.manifest_hash,
        )

        print(
            "Expected database counts:",
            json.dumps(counts, sort_keys=True),
        )

        print(
            "Expected total records:",
            sum(counts.values()),
        )

        print(
            "Evaluation intents:",
            prepared.catalog.intent_count,
        )

        print(
            "Warnings:",
            prepared.warnings,
        )

        if args.dry_run:
            print("[SUCCESS] Dry-run completed. No database connection or writes.")

            return 0

        print("Selected target:", args.target)

        database = create_database(args.target)

        verify_database_revision(database)

        print("[SUCCESS] Database endpoint and schema verified.")

        if args.verify_only:
            with database.session() as session:
                session.execute(text("SET TRANSACTION READ ONLY"))

                batch = session.execute(
                    select(IngestionBatch).where(
                        IngestionBatch.manifest_hash == prepared.manifest_hash
                    )
                ).scalar_one_or_none()

                if batch is None:
                    raise IngestionCLIError("Matching ingestion batch was not found.")

                actual_counts = verify_catalog(
                    session,
                    prepared,
                    batch.id,
                )

                print("Batch ID:", batch.id)

                print(
                    "Verified counts:",
                    json.dumps(
                        actual_counts,
                        sort_keys=True,
                    ),
                )

            print("[SUCCESS] Existing catalog verified.")

            return 0

        confirmation = "INGEST-TEST" if args.target == "test" else "INGEST-MAIN"

        answer = input(f"Type {confirmation} to confirm: ").strip()

        if answer != confirmation:
            print("[CANCELLED] No catalog changes made.")
            return 1

        result = ingest_catalog(
            database,
            prepared,
        )

        print("Status:", result.status)
        print("Batch ID:", result.batch_id)
        print("Manifest hash:", result.manifest_hash)

        print(
            "Verified counts:",
            json.dumps(
                result.counts,
                sort_keys=True,
            ),
        )

        print("[SUCCESS] Catalog transaction completed.")

        return 0

    except IngestionCLIError as exc:
        print(
            f"[ERROR] {exc}",
            file=sys.stderr,
        )

        return 1

    except Exception as exc:
        print(
            f"[ERROR] Operation failed: {type(exc).__name__}",
            file=sys.stderr,
        )

        return 1

    finally:
        if database is not None:
            database.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
