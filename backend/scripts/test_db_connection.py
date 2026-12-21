from pathlib import Path

import psycopg
from dotenv import dotenv_values


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    config = dotenv_values(root / ".env")
    database_url = config.get("DATABASE_URL")

    if not database_url:
        print("[FAILED] DATABASE_URL is missing.")
        return 1

    try:
        with psycopg.connect(
            database_url,
            connect_timeout=15,
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT current_database(), current_setting('server_version'), 1"
                )
                database, version, result = cursor.fetchone()

        print("[SUCCESS] PostgreSQL connection established.")
        print(f"Database: {database}")
        print(f"PostgreSQL version: {version}")
        print(f"Connection test: {result}")
        return 0

    except Exception as error:
        print("[FAILED] PostgreSQL connection failed.")
        print(f"Error type: {type(error).__name__}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
