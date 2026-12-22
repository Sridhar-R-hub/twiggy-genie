"""Diagnose the main database connection without exposing credentials."""

from pathlib import Path

import psycopg
from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    config = dotenv_values(
        PROJECT_ROOT / ".env.migration",
        interpolate=False,
    )

    database_url = config.get("DATABASE_URL")

    if not database_url:
        print("[FAILED] Database URL is missing.")
        return 1

    try:
        with psycopg.connect(
            database_url,
            connect_timeout=20,
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database(), 1")
                database, result = cursor.fetchone()

        print("[SUCCESS] Direct connection established.")
        print(f"Database: {database}")
        print(f"Connection test: {result}")
        return 0

    except psycopg.OperationalError as error:
        message = str(error).lower()

        patterns = {
            "password authentication failed": "Authentication failed",
            "could not translate host": "DNS resolution failed",
            "timeout": "Connection timed out",
            "connection refused": "Connection refused",
            "endpoint is disabled": "Neon endpoint disabled",
            "channel binding": "Channel binding issue",
            "ssl": "SSL connection issue",
            "network is unreachable": "Network unreachable",
            "server closed": "Server closed the connection",
        }

        print("[FAILED] Direct database connection.")
        print(f"Error type: {type(error).__name__}")
        print(f"SQLSTATE: {error.sqlstate or 'Unavailable'}")

        matched = False

        for pattern, diagnosis in patterns.items():
            if pattern in message:
                print(f"Diagnosis: {diagnosis}")
                matched = True

        if not matched:
            print("Diagnosis: Unclassified connection error")

        return 1

    except Exception as error:
        print(f"[FAILED] Error type: {type(error).__name__}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
