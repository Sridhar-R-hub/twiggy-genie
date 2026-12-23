"""Guarded, transactional cart migration on the isolated authentication branch."""

import argparse
import hashlib
from dataclasses import dataclass

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, Connection, make_url
from sqlalchemy.pool import NullPool

from backend.scripts.verify_auth_database import (
    AUTH_REVISION,
    AUTH_TABLES,
    CART_REVISION,
    CART_TABLES,
    EXPECTED_COUNTS,
    EXPECTED_DATABASE,
    EXPECTED_HOST,
    EXPECTED_MANIFEST,
    PROJECT_ROOT,
    get_test_database_url,
)
from backend.scripts.verify_auth_main import get_main_database_url

VERIFIED_CATALOG_FINGERPRINT = (
    "30aa4a334537c2260775c41add876c594a52deb8a2bca415b6acda1bc9edf925"
)
APPROVAL = "MIGRATE-CART-TEST"
BASE_TABLES = set(EXPECTED_COUNTS) | AUTH_TABLES | {"alembic_version"}


class CartMigrationGuardError(RuntimeError):
    """A safe migration precondition was not met."""


@dataclass(frozen=True)
class Snapshot:
    revision: str
    fingerprint: str


def require(condition: bool, message: str) -> None:
    if not condition:
        raise CartMigrationGuardError(message)


def approved_url() -> URL:
    """Check both configurations, without connecting to the main database."""
    test = make_url(get_test_database_url())
    main = make_url(get_main_database_url())
    require(test.host == EXPECTED_HOST, "Unexpected isolated database endpoint.")
    require(test.host != main.host, "Test and main database endpoints match.")
    return test.set(drivername="postgresql+psycopg")


def migration_config(connection: Connection) -> Config:
    """Bind Alembic to this exact connection and validate the revision graph."""
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "alembic"))
    script = ScriptDirectory.from_config(config)
    require(
        script.get_current_head() == CART_REVISION, "Unexpected local migration head."
    )
    require(
        script.get_revision(CART_REVISION).down_revision == AUTH_REVISION,
        "Unexpected cart migration parent.",
    )
    config.attributes["connection"] = connection
    return config


def set_local_limits(connection: Connection) -> None:
    connection.execute(text("SET LOCAL search_path TO public"))
    connection.execute(text("SET LOCAL lock_timeout = '10s'"))
    connection.execute(text("SET LOCAL statement_timeout = '60s'"))


def catalog_digest(connection: Connection) -> str:
    """Fingerprint the complete original catalog, including all column values."""
    digest = hashlib.sha256()
    for table in sorted(EXPECTED_COUNTS):
        digest.update(table.encode("utf-8"))
        # Table identifiers are fixed application constants, not user input.
        rows = connection.execute(
            text(
                f'SELECT to_jsonb(t)::text FROM public."{table}" AS t '
                'ORDER BY to_jsonb(t)::text COLLATE "C"'
            )
        )
        for row in rows:
            data = row[0].encode("utf-8")
            digest.update(len(data).to_bytes(8, "big"))
            digest.update(data)
    return digest.hexdigest()


def inspect_snapshot(connection: Connection) -> Snapshot:
    """Check the catalog, revision, exact table set and empty test identities."""
    require(
        connection.execute(text("SELECT current_database()")).scalar_one()
        == EXPECTED_DATABASE,
        "Connected to an unexpected database.",
    )
    revisions = (
        connection.execute(text("SELECT version_num FROM public.alembic_version"))
        .scalars()
        .all()
    )
    require(len(revisions) == 1, "Unexpected migration revision count.")
    revision = revisions[0]
    require(
        revision in {AUTH_REVISION, CART_REVISION},
        "Isolated database is not at an approved cart migration revision.",
    )
    expected = BASE_TABLES | (CART_TABLES if revision == CART_REVISION else set())
    tables = set(inspect(connection).get_table_names(schema="public"))
    require(tables == expected, "Unexpected public database tables.")

    print(f"Migration revision: {revision}")
    for table, count in sorted(EXPECTED_COUNTS.items()):
        actual = connection.execute(
            text(f'SELECT COUNT(*) FROM public."{table}"')
        ).scalar_one()
        require(actual == count, f"Unexpected catalog count for {table}.")
        print(f"[PASS] {table}: {actual}")
    batch = connection.execute(
        text("SELECT manifest_hash, status FROM public.ingestion_batches")
    ).one()
    require(
        tuple(batch) == (EXPECTED_MANIFEST, "complete"),
        "Dataset manifest or ingestion state differs from baseline.",
    )
    fingerprint = catalog_digest(connection)
    require(
        fingerprint == VERIFIED_CATALOG_FINGERPRINT,
        "Catalog fingerprint differs from the approved baseline.",
    )
    print(f"[PASS] Catalog fingerprint: {fingerprint}")

    empty = AUTH_TABLES | (CART_TABLES if revision == CART_REVISION else set())
    for table in sorted(empty):
        count = connection.execute(
            text(f'SELECT COUNT(*) FROM public."{table}"')
        ).scalar_one()
        require(count == 0, f"Isolated test table {table} must be empty.")
        print(f"[PASS] {table}: 0 records")
    return Snapshot(revision, fingerprint)


def inspect_read_only(url: URL) -> Snapshot:
    """Verify a committed database snapshot without writing any records."""
    engine = create_engine(
        url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 15},
        hide_parameters=True,
    )
    try:
        with engine.begin() as connection:
            connection.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            set_local_limits(connection)
            snapshot = inspect_snapshot(connection)
            config = migration_config(connection)
            if snapshot.revision == CART_REVISION:
                command.check(config)
                print("[PASS] SQLAlchemy/Alembic schema drift check.")
            return snapshot
    finally:
        engine.dispose()


def upgrade_atomic(url: URL, before: Snapshot) -> None:
    """Lock the test schema, upgrade, and verify before committing DDL."""
    require(approved_url() == url, "Database configuration changed after approval.")
    require(before.revision == AUTH_REVISION, "Unexpected pre-upgrade revision.")
    engine = create_engine(
        url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 15},
        hide_parameters=True,
    )
    try:
        with engine.begin() as connection:
            set_local_limits(connection)
            connection.execute(
                text("LOCK TABLE public.alembic_version IN ACCESS EXCLUSIVE MODE")
            )
            # Serialize migration and prevent catalog/auth writes until commit.
            locked = ", ".join(
                f'public."{name}"' for name in sorted(BASE_TABLES - {"alembic_version"})
            )
            connection.execute(text(f"LOCK TABLE {locked} IN SHARE ROW EXCLUSIVE MODE"))
            require(
                inspect_snapshot(connection) == before, "Pre-upgrade state changed."
            )
            config = migration_config(connection)
            command.upgrade(config, CART_REVISION)
            after = inspect_snapshot(connection)
            require(after.revision == CART_REVISION, "Cart revision was not applied.")
            require(after.fingerprint == before.fingerprint, "Catalog rows changed.")
            command.check(config)
            print("[PASS] Schema and data verified within the migration transaction.")
        print("[PASS] Cart migration transaction committed.")
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("verify", "upgrade"), nargs="?", default="verify"
    )
    args = parser.parse_args(argv)
    try:
        url = approved_url()
        print("=== ISOLATED CART DATABASE ===")
        print(f"Target: {EXPECTED_HOST}")
        print("Main database is not connected to or modified.")
        before = inspect_read_only(url)
        if args.action == "verify":
            print("[SUCCESS] Read-only verification completed.")
            return 0

        require(before.revision == AUTH_REVISION, "Cart migration is already applied.")
        print(f"Plan: {AUTH_REVISION} -> {CART_REVISION}")
        print("Create carts and cart_items. Existing catalog/auth rows are locked.")
        print("No downgrade, deletion, or main database migration will run.")
        if input(f"Type {APPROVAL} to continue: ").strip() != APPROVAL:
            print("[CANCELLED] No migration was executed.")
            return 1

        upgrade_atomic(url, before)
        require(
            approved_url() == url,
            "Database configuration changed before final verification.",
        )
        committed = inspect_read_only(url)
        require(committed.revision == CART_REVISION, "Committed revision differs.")
        require(committed.fingerprint == before.fingerprint, "Catalog changed.")
        print(
            "[SUCCESS] Isolated cart migration and committed-state verification passed."
        )
        return 0
    except CartMigrationGuardError as exc:
        print(f"[BLOCKED] {exc}")
    except Exception as exc:
        # Never display a raw database URL, query parameters, or credential errors.
        print(f"[FAILED] Cart migration check encountered {type(exc).__name__}.")
    print("Inspect with the read-only verify command before any retry.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
