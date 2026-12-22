"""Run catalog migrations against the isolated test branch."""

import os
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

PROJECT_ROOT = Path(__file__).resolve().parents[2]

TEST_ENV_FILE = PROJECT_ROOT / ".env.migration-test"
PRODUCTION_ENV_FILE = PROJECT_ROOT / ".env"

EXPECTED_TEST_ENDPOINT = "ep-cool-firefly-bic8u48o"

ALLOWED_COMMANDS = {
    "current": ["current"],
    "upgrade": ["upgrade", "head"],
    "downgrade": ["downgrade", "base"],
    "check": ["check"],
}


def endpoint_name(host: str | None) -> str:
    """Extract the Neon endpoint identifier."""
    return (host or "").split(".")[0].removesuffix("-pooler")


def main() -> int:
    """Validate the target before running any migration."""
    action = sys.argv[1] if len(sys.argv) == 2 else ""

    if action not in {"verify", *ALLOWED_COMMANDS}:
        print("Usage: migration_test verify|current|upgrade|downgrade|check")
        return 1

    test_url = dotenv_values(TEST_ENV_FILE).get("DATABASE_URL")
    production_url = dotenv_values(PRODUCTION_ENV_FILE).get("DATABASE_URL")

    if not test_url or not production_url:
        print("[BLOCKED] Required database configuration is missing.")
        return 1

    try:
        test = make_url(test_url)
        production = make_url(production_url)

        if test.drivername not in {
            "postgresql",
            "postgres",
            "postgresql+psycopg",
        }:
            print("[BLOCKED] Unsupported database driver.")
            return 1

        test_endpoint = endpoint_name(test.host)
        production_endpoint = endpoint_name(production.host)

        if not production_endpoint:
            print("[BLOCKED] Production endpoint is missing.")
            return 1

        if test_endpoint == production_endpoint:
            print("[BLOCKED] Test and production endpoints match.")
            return 1

        if test_endpoint != EXPECTED_TEST_ENDPOINT:
            print("[BLOCKED] Unexpected test endpoint.")
            return 1

        if not test.host or not test.host.endswith(".aws.neon.tech"):
            print("[BLOCKED] Unexpected database hostname.")
            return 1

        if "-pooler" in test.host:
            print("[BLOCKED] A direct connection is required.")
            return 1

        if test.database != "neondb":
            print("[BLOCKED] Unexpected database name.")
            return 1

        test = test.set(drivername="postgresql+psycopg")

        engine = create_engine(
            test,
            poolclass=NullPool,
            connect_args={"connect_timeout": 15},
            hide_parameters=True,
        )

        try:
            with engine.connect() as connection:
                database = connection.execute(
                    text("SELECT current_database()")
                ).scalar_one()

                tables = sorted(inspect(connection).get_table_names(schema="public"))

                if database != "neondb":
                    print("[BLOCKED] Connected to unexpected database.")
                    return 1

                print("[SUCCESS] Test database connected.")
                print(f"Test endpoint: {test_endpoint}")
                print(f"Database: {database}")
                print("Production endpoint differs: True")
                print("Connection pooling: Disabled")
                print(f"Existing tables: {tables}")

        finally:
            engine.dispose()

        if action == "verify":
            return 0

        if action == "downgrade":
            confirmation = input("Type DOWNGRADE-TEST to confirm: ")
            if confirmation != "DOWNGRADE-TEST":
                print("[CANCELLED] Downgrade not executed.")
                return 1

        environment = os.environ.copy()
        environment["DATABASE_URL"] = test_url

        print(f"[RUNNING] Test migration action: {action}", flush=True)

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
        print("[FAILED] Test migration operation failed.")
        print(f"Error type: {type(error).__name__}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
