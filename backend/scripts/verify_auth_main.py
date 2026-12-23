"""Read-only verification of the main authentication database."""

from pathlib import Path

import psycopg
from dotenv import dotenv_values
from psycopg import sql
from sqlalchemy.engine import make_url

from backend.scripts.migrate_auth_test import catalog_fingerprint
from backend.scripts.verify_auth_database import (
    AUTH_REVISION,
    CATALOG_REVISION,
    EXPECTED_COUNTS,
    EXPECTED_MANIFEST,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_HOST = "ep-aged-hill-bih7wkh2.c-5.ap-southeast-1.aws.neon.tech"

EXPECTED_POOLED_HOST = "ep-aged-hill-bih7wkh2-pooler.c-5.ap-southeast-1.aws.neon.tech"

EXPECTED_DATABASE = "neondb"

AUTH_TABLES = {
    "users",
    "profiles",
    "addresses",
    "profile_allergens",
}

CATALOG_TABLES = set(EXPECTED_COUNTS) | {"alembic_version"}


def get_main_database_url() -> str:
    """Validate the main direct connection without exposing credentials."""

    migration_config = dotenv_values(
        PROJECT_ROOT / ".env.migration",
        interpolate=False,
    )

    application_config = dotenv_values(
        PROJECT_ROOT / ".env",
        interpolate=False,
    )

    migration_url = migration_config.get("DATABASE_URL")
    application_url = application_config.get("DATABASE_URL")

    if not migration_url or not application_url:
        raise RuntimeError("Required main database configuration is missing.")

    migration = make_url(migration_url)
    application = make_url(application_url)

    allowed_drivers = {
        "postgresql",
        "postgres",
        "postgresql+psycopg",
    }

    for url in (migration, application):
        if url.drivername not in allowed_drivers:
            raise RuntimeError("Unsupported database driver.")

        if url.database != EXPECTED_DATABASE:
            raise RuntimeError("Unexpected database name.")

        if url.port not in (None, 5432):
            raise RuntimeError("Unexpected database port.")

        if url.username != "neondb_owner":
            raise RuntimeError("Unexpected database role.")

        if not url.password:
            raise RuntimeError("Database password is missing.")

        if set(url.query) - {
            "sslmode",
            "channel_binding",
        }:
            raise RuntimeError("Unsupported database connection options.")

        if url.query.get("sslmode") not in {
            "require",
            "verify-ca",
            "verify-full",
        }:
            raise RuntimeError("Secure database connection is required.")

        if url.query.get("channel_binding") not in {
            None,
            "require",
            "prefer",
        }:
            raise RuntimeError("Unsupported channel binding configuration.")

    if migration.host != EXPECTED_HOST:
        raise RuntimeError("Main direct database endpoint does not match.")

    if application.host not in {
        EXPECTED_HOST,
        EXPECTED_POOLED_HOST,
    }:
        raise RuntimeError("Application database endpoint does not match.")

    return migration.set(drivername="postgresql").render_as_string(hide_password=False)


def verify_main_database(database_url: str) -> str:
    """Verify schema and catalog records using read-only transactions."""

    approved_url = get_main_database_url()

    if make_url(database_url) != make_url(approved_url):
        raise RuntimeError("Unapproved database target.")

    with psycopg.connect(
        database_url,
        connect_timeout=15,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")

            cursor.execute("SELECT current_database()")

            database = cursor.fetchone()

            if database != (EXPECTED_DATABASE,):
                raise RuntimeError("Connected to an unexpected database.")

            print("[PASS] Main database connection verified.")
            print(f"Database: {EXPECTED_DATABASE}")

            cursor.execute("SELECT version_num FROM public.alembic_version")

            revisions = cursor.fetchall()

            if len(revisions) != 1:
                raise RuntimeError("Unexpected migration revision count.")

            revision = revisions[0][0]

            if revision not in {
                CATALOG_REVISION,
                AUTH_REVISION,
            }:
                raise RuntimeError("Unexpected database migration revision.")

            print(f"Migration revision: {revision}")

            cursor.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_type = 'BASE TABLE'
                """
            )

            actual_tables = {row[0] for row in cursor.fetchall()}

            expected_tables = set(CATALOG_TABLES)

            if revision == AUTH_REVISION:
                expected_tables.update(AUTH_TABLES)

            if actual_tables != expected_tables:
                raise RuntimeError("Main database schema does not match revision.")

            print(f"[PASS] Expected schema: {len(actual_tables)} tables.")

            print("\n--- Main catalog verification ---")

            total_records = 0

            for table, expected in EXPECTED_COUNTS.items():
                cursor.execute(
                    sql.SQL("SELECT COUNT(*) FROM {}").format(
                        sql.Identifier("public", table)
                    )
                )

                row = cursor.fetchone()

                if row is None:
                    raise RuntimeError(f"Could not verify table: {table}")

                actual = row[0]

                if actual != expected:
                    raise RuntimeError(f"Unexpected record count: {table}")

                total_records += actual

                print(f"[PASS] {table}: {actual}")

            cursor.execute(
                """
                SELECT manifest_hash, status
                FROM public.ingestion_batches
                """
            )

            batches = cursor.fetchall()

            if batches != [(EXPECTED_MANIFEST, "complete")]:
                raise RuntimeError("Dataset manifest or ingestion status mismatch.")

            print("[PASS] Dataset manifest matches.")
            print("[PASS] Ingestion batch is complete.")
            print(f"[PASS] Total catalog records: {total_records}")

            print("\n--- Authentication schema ---")

            if revision == CATALOG_REVISION:
                print("[PASS] Authentication tables have not been created.")

            else:
                for table in sorted(AUTH_TABLES):
                    cursor.execute(
                        sql.SQL("SELECT COUNT(*) FROM {}").format(
                            sql.Identifier("public", table)
                        )
                    )

                    row = cursor.fetchone()

                    if row is None:
                        raise RuntimeError(f"Could not verify table: {table}")

                    print(f"{table}: {row[0]}")

            return revision


def main() -> int:
    """Run read-only main database preflight checks."""

    try:
        print("--- Main database preflight ---")
        print("Mode: READ ONLY")
        print("No database migration will be executed.")

        database_url = get_main_database_url()

        print(f"Approved endpoint: {EXPECTED_HOST}")

        revision = verify_main_database(database_url)

        fingerprint = catalog_fingerprint(database_url)

        print("\n--- Catalog fingerprint ---")
        print(f"SHA-256: {fingerprint}")

        if revision == CATALOG_REVISION:
            print("\n[SUCCESS] Main database preflight passed.")
            print("Authentication migration is pending approval.")

        else:
            print("\n[SUCCESS] Main authentication schema verified.")
            print("Authentication migration is already applied.")

        return 0

    except RuntimeError as exc:
        print(f"[FAILED] {exc}")
        return 1

    except Exception as exc:
        print(f"[FAILED] Main database verification encountered {type(exc).__name__}.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
