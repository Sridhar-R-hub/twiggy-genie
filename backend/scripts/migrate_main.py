"""Safely apply migrations to the main PostgreSQL database."""

import os
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

PROJECT_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_HOST = "ep-aged-hill-bih7wkh2.c-5.ap-southeast-1.aws.neon.tech"

EXPECTED_DATABASE = "neondb"

CATALOG_TABLES = {
    "ingestion_batches",
    "restaurants",
    "dishes",
    "allergens",
    "dish_allergens",
}

ALLOWED_COMMANDS = {
    "current": ["current"],
    "upgrade": ["upgrade", "head"],
    "check": ["check"],
}


def main() -> int:
    """Verify the main database before executing migrations."""

    action = sys.argv[1] if len(sys.argv) == 2 else ""

    if action not in {"verify", *ALLOWED_COMMANDS}:
        print("Usage: migrate_main verify|current|upgrade|check")
        return 1

    try:
        migration_url = dotenv_values(
            PROJECT_ROOT / ".env.migration",
            interpolate=False,
        ).get("DATABASE_URL")

        application_url = dotenv_values(
            PROJECT_ROOT / ".env",
            interpolate=False,
        ).get("DATABASE_URL")

        if not migration_url or not application_url:
            print("[BLOCKED] Database configuration missing.")
            return 1

        migration = make_url(migration_url)
        application = make_url(application_url)

        if migration.drivername not in {
            "postgresql",
            "postgres",
            "postgresql+psycopg",
        }:
            print("[BLOCKED] Unsupported database driver.")
            return 1

        if migration.host != EXPECTED_HOST:
            print("[BLOCKED] Unexpected migration hostname.")
            return 1

        if migration.database != EXPECTED_DATABASE:
            print("[BLOCKED] Unexpected database name.")
            return 1

        application_host = (application.host or "").replace("-pooler.", ".", 1)

        if application_host != migration.host:
            print("[BLOCKED] Application and migration hosts differ.")
            return 1

        if application.database != migration.database:
            print("[BLOCKED] Application and migration databases differ.")
            return 1

        if migration.query.get("sslmode") not in {
            "require",
            "verify-ca",
            "verify-full",
        }:
            print("[BLOCKED] Secure database connection required.")
            return 1

        engine = create_engine(
            migration.set(drivername="postgresql+psycopg"),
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

                if database != EXPECTED_DATABASE:
                    print("[BLOCKED] Connected to unexpected database.")
                    return 1

                tables = set(inspect(connection).get_table_names(schema="public"))

                print("[SUCCESS] Main database connected.")
                print(f"Hostname: {migration.host}")
                print(f"Database: {database}")
                print("Application endpoint matches: True")
                print("Direct connection: True")
                print(f"Existing tables: {sorted(tables)}")

                if action == "upgrade":
                    if tables - {"alembic_version"}:
                        print("[BLOCKED] Initial schema is not empty.")
                        return 1

                    if "alembic_version" in tables:
                        revisions = (
                            connection.execute(
                                text("SELECT version_num FROM public.alembic_version")
                            )
                            .scalars()
                            .all()
                        )

                        if revisions:
                            print("[BLOCKED] Existing migration revision.")
                            return 1

        finally:
            engine.dispose()

        if action == "verify":
            return 0

        if action == "upgrade":
            confirmation = input("Type MIGRATE-MAIN to confirm: ")

            if confirmation != "MIGRATE-MAIN":
                print("[CANCELLED] Migration not executed.")
                return 1

        environment = os.environ.copy()
        environment["DATABASE_URL"] = migration_url

        print(
            f"[RUNNING] Main migration action: {action}",
            flush=True,
        )

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                *ALLOWED_COMMANDS[action],
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            check=False,
        )

        return result.returncode

    except Exception as error:
        print("[FAILED] Main database operation failed.")
        print(f"Error type: {type(error).__name__}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
