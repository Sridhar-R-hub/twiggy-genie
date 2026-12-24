"""Verify the isolated authentication test database."""

from pathlib import Path

import psycopg
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_HOST = "ep-frosty-rain-bibzq96o.c-5.ap-southeast-1.aws.neon.tech"

EXPECTED_DATABASE = "neondb"

CATALOG_REVISION = "0e6e4822aea2"
AUTH_REVISION = "a6b0f3d9c2e1"
CART_REVISION = "b7e4f2a19c60"
CART_TABLES = {"carts", "cart_items"}
ORDER_REVISION = "c8f5a3d20b71"
ORDER_TABLES = {"order_confirmations", "orders", "order_items", "order_events"}
CART_COMPATIBLE_REVISIONS = {CART_REVISION, ORDER_REVISION}
AUTH_COMPATIBLE_REVISIONS = {AUTH_REVISION, *CART_COMPATIBLE_REVISIONS}

EXPECTED_MANIFEST = "157292f96b333a5c7e8950b25408090bb2c6845dd32eba6281ee2a170690eb7f"

EXPECTED_COUNTS = {
    "ingestion_batches": 1,
    "restaurants": 120,
    "dishes": 3000,
    "allergens": 7,
    "dish_allergens": 3133,
}

AUTH_TABLES = {
    "users",
    "profiles",
    "addresses",
    "profile_allergens",
}


def get_test_database_url() -> str:
    """Load and validate the isolated test database URL."""

    config = dotenv_values(
        PROJECT_ROOT / ".env.auth-test",
        interpolate=False,
    )

    raw_url = config.get("DATABASE_URL")

    if not raw_url:
        raise RuntimeError("Test database URL is missing.")

    url = make_url(raw_url)

    if url.host != EXPECTED_HOST:
        raise RuntimeError("Unsafe database endpoint rejected.")

    if url.database != EXPECTED_DATABASE:
        raise RuntimeError("Unexpected database name.")

    if url.drivername not in {
        "postgres",
        "postgresql",
        "postgresql+psycopg",
    }:
        raise RuntimeError("Unsupported database driver.")

    if url.port not in {None, 5432}:
        raise RuntimeError("Unexpected database port.")

    if set(url.query) - {"sslmode", "channel_binding"}:
        raise RuntimeError("Unexpected connection parameters.")

    if url.query.get("sslmode") not in {
        "require",
        "verify-ca",
        "verify-full",
    }:
        raise RuntimeError("SSL is required.")

    if url.username != "neondb_owner" or not url.password:
        raise RuntimeError("Invalid database credentials.")

    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def verify_database() -> None:
    """Verify migration state, catalog counts and manifest."""

    database_url = get_test_database_url()

    with psycopg.connect(
        database_url,
        connect_timeout=15,
    ) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")

        print("[SUCCESS] Connected to isolated test database.")

        database_name = connection.execute("SELECT current_database()").fetchone()[0]

        if database_name != EXPECTED_DATABASE:
            raise RuntimeError("Unexpected connected database.")

        revisions = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchall()

        if len(revisions) != 1:
            raise RuntimeError("Unexpected migration state.")

        revision = revisions[0][0]

        if revision not in {CATALOG_REVISION, *AUTH_COMPATIBLE_REVISIONS}:
            raise RuntimeError("Unexpected migration revision.")

        print(f"Database: {database_name}")
        print(f"Migration revision: {revision}")

        tables = {
            row[0]
            for row in connection.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                AND table_type = 'BASE TABLE'
                """
            ).fetchall()
        }

        expected_tables = set(EXPECTED_COUNTS) | {"alembic_version"}

        if revision in AUTH_COMPATIBLE_REVISIONS:
            expected_tables |= AUTH_TABLES
        if revision in CART_COMPATIBLE_REVISIONS:
            expected_tables |= CART_TABLES
        if revision == ORDER_REVISION:
            expected_tables |= ORDER_TABLES

        if tables != expected_tables:
            raise RuntimeError("Unexpected database tables.")

        print("\n--- Catalog record verification ---")

        total_records = 0

        for table, expected in EXPECTED_COUNTS.items():
            query = psycopg.sql.SQL("SELECT COUNT(*) FROM {}").format(
                psycopg.sql.Identifier("public", table)
            )

            actual = connection.execute(query).fetchone()[0]

            if actual != expected:
                raise RuntimeError(f"{table}: expected {expected}, found {actual}")

            total_records += actual
            print(f"[PASS] {table}: {actual}")

        batch = connection.execute(
            """
            SELECT manifest_hash, status
            FROM ingestion_batches
            """
        ).fetchone()

        if batch is None:
            raise RuntimeError("Ingestion batch is missing.")

        manifest_hash, batch_status = batch

        if manifest_hash != EXPECTED_MANIFEST:
            raise RuntimeError("Dataset manifest mismatch.")

        if batch_status != "complete":
            raise RuntimeError("Dataset ingestion is incomplete.")

        print("\n[PASS] Dataset manifest matches.")
        print("[PASS] Ingestion batch is complete.")
        print(f"[PASS] Total catalog records: {total_records}")

        print("\n--- Authentication tables ---")

        if revision == CATALOG_REVISION:
            print("[PASS] Authentication tables not yet created.")

        else:
            for table in sorted(AUTH_TABLES):
                query = psycopg.sql.SQL("SELECT COUNT(*) FROM {}").format(
                    psycopg.sql.Identifier("public", table)
                )

                count = connection.execute(query).fetchone()[0]
                print(f"[PASS] {table}: {count}")

        if revision in CART_COMPATIBLE_REVISIONS:
            print("\n--- Cart tables ---")
            for table in sorted(CART_TABLES):
                query = psycopg.sql.SQL("SELECT COUNT(*) FROM {}").format(
                    psycopg.sql.Identifier("public", table)
                )
                count = connection.execute(query).fetchone()[0]
                print(f"[PASS] {table}: {count}")

        if revision == ORDER_REVISION:
            print("\n--- Order tables ---")
            for table in sorted(ORDER_TABLES):
                query = psycopg.sql.SQL("SELECT COUNT(*) FROM {}").format(
                    psycopg.sql.Identifier("public", table)
                )
                print(f"[PASS] {table}: {connection.execute(query).fetchone()[0]}")

        print("\n[SUCCESS] Database verification completed.")


def main() -> int:
    """Run verification without exposing connection secrets."""

    try:
        verify_database()
        return 0

    except RuntimeError as error:
        print(f"[ERROR] {error}")
        return 1

    except Exception as error:
        print(f"[ERROR] Verification failed: {type(error).__name__}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
