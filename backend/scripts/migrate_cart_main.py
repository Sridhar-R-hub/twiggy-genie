"""Guarded main cart migration; default is read-only. Never downgrades."""

import argparse
import hashlib
from dataclasses import dataclass, field

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import MetaData, create_engine, inspect, text
from sqlalchemy.engine import URL, Connection, make_url
from sqlalchemy.pool import NullPool

from backend.app.models import Cart
from backend.scripts.migrate_cart_test import (
    BASE_TABLES,
    VERIFIED_CATALOG_FINGERPRINT,
    CartMigrationGuardError,
    catalog_digest,
    migration_config,
    require,
    set_local_limits,
)
from backend.scripts.migrate_cart_test import (
    inspect_read_only as inspect_test_read_only,
)
from backend.scripts.verify_auth_database import (
    AUTH_REVISION,
    AUTH_TABLES,
    CART_REVISION,
    CART_TABLES,
    EXPECTED_COUNTS,
    EXPECTED_DATABASE,
    EXPECTED_MANIFEST,
    get_test_database_url,
)
from backend.scripts.verify_auth_database import EXPECTED_HOST as TEST_HOST
from backend.scripts.verify_auth_main import EXPECTED_HOST as MAIN_HOST
from backend.scripts.verify_auth_main import get_main_database_url

APPROVAL = "MIGRATE-CART-MAIN"
Counts = tuple[tuple[str, int], ...]
EMPTY_CART_COUNTS = tuple((name, 0) for name in sorted(CART_TABLES))


@dataclass(frozen=True, repr=False)
class Targets:
    main: URL
    test: URL


@dataclass(frozen=True)
class MainSnapshot:
    revision: str
    catalog_fingerprint: str
    auth_counts: Counts
    auth_fingerprint: str = field(repr=False)
    cart_counts: Counts


def approved_targets() -> Targets:
    """Validate the direct main URL, app URL and isolated test URL from files."""
    main = make_url(get_main_database_url()).set(drivername="postgresql+psycopg")
    test = make_url(get_test_database_url()).set(drivername="postgresql+psycopg")
    require(main.host == MAIN_HOST, "Unexpected main database endpoint.")
    require(test.host == TEST_HOST, "Unexpected isolated database endpoint.")
    require(main.host != test.host, "Main and test database endpoints match.")
    return Targets(main, test)


def parent_metadata() -> MetaData:
    """Return historical authentication metadata; the cart head gate stays strict."""
    metadata = MetaData(naming_convention=Cart.metadata.naming_convention)
    for table in Cart.metadata.sorted_tables:
        if table.name not in CART_TABLES | {
            "order_confirmations",
            "orders",
            "order_items",
            "order_events",
        }:
            table.to_metadata(metadata)
    require(
        set(metadata.tables) == BASE_TABLES - {"alembic_version"},
        "Unexpected local parent metadata.",
    )
    return metadata


def check_schema(connection: Connection, revision: str) -> None:
    """Verify the appropriate metadata for each revision and local graph."""
    config = migration_config(connection)
    if revision == AUTH_REVISION:
        context = MigrationContext.configure(
            connection,
            opts={"compare_type": True, "compare_server_default": True},
        )
        require(
            not compare_metadata(context, parent_metadata()),
            "Pre-upgrade authentication schema drift detected.",
        )
    else:
        require(revision == CART_REVISION, "Unsupported schema revision.")
        command.check(config)
    print("[PASS] SQLAlchemy/Alembic schema drift check.")


def auth_state(connection: Connection) -> tuple[Counts, str]:
    """Fingerprint auth rows without querying raw emails, hashes or addresses.

    Hash each canonical JSON row inside PostgreSQL. Only fixed-length digests
    cross the connection; neither the rows nor aggregate digest are printed.
    """
    digest = hashlib.sha256()
    counts = []
    for table in sorted(AUTH_TABLES):
        digest.update(table.encode("utf-8") + b"\0")
        rows = connection.execute(
            text(
                "SELECT row_hash FROM (SELECT "
                "pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to("
                "pg_catalog.to_jsonb(t)::text, 'UTF8')), 'hex') AS row_hash "
                f'FROM public."{table}" AS t) AS hashed '
                'ORDER BY row_hash COLLATE "C"'
            )
        )
        count = 0
        for row in rows:
            digest.update(bytes.fromhex(row[0]))
            count += 1
        counts.append((table, count))
        print(f"[PASS] {table}: {count} records")
    return tuple(counts), digest.hexdigest()


def inspect_snapshot(connection: Connection) -> MainSnapshot:
    """Inspect only the verified target's current catalog and commerce schema."""
    require(
        connection.execute(text("SELECT current_database()")).scalar_one()
        == EXPECTED_DATABASE,
        "Connected to an unexpected database.",
    )
    require(
        connection.execute(text("SELECT current_user")).scalar_one() == "neondb_owner",
        "Connected with an unexpected database role.",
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
        "Main database is not at an approved cart migration revision.",
    )
    expected = BASE_TABLES | (CART_TABLES if revision == CART_REVISION else set())
    require(
        set(inspect(connection).get_table_names(schema="public")) == expected,
        "Unexpected main public database tables.",
    )
    print(f"Migration revision: {revision}")
    print(f"[PASS] Expected schema: {len(expected)} tables.")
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

    auth_counts, auth_fingerprint = auth_state(connection)
    cart_counts = ()
    if revision == CART_REVISION:
        cart_counts = tuple(
            (
                table,
                connection.execute(
                    text(f'SELECT COUNT(*) FROM public."{table}"')
                ).scalar_one(),
            )
            for table in sorted(CART_TABLES)
        )
        for table, count in cart_counts:
            print(f"[PASS] {table}: {count} records")
    else:
        print("[PASS] Cart tables have not been created.")
    return MainSnapshot(
        revision, fingerprint, auth_counts, auth_fingerprint, cart_counts
    )


def new_engine(url: URL):
    return create_engine(
        url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 15},
        hide_parameters=True,
    )


def inspect_main_read_only(url: URL) -> MainSnapshot:
    """Verify main in a consistent read-only transaction; no table writes."""
    require(approved_targets().main == url, "Unapproved main database target.")
    engine = new_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            set_local_limits(connection)
            snapshot = inspect_snapshot(connection)
            check_schema(connection, snapshot.revision)
            return snapshot
    finally:
        engine.dispose()


def require_preserved(before: MainSnapshot, after: MainSnapshot) -> None:
    """Prove existing data survived and the new cart tables start empty."""
    require(before.revision == AUTH_REVISION, "Unexpected source revision.")
    require(after.revision == CART_REVISION, "Cart revision was not applied.")
    require(
        after.catalog_fingerprint == before.catalog_fingerprint,
        "Catalog rows changed.",
    )
    require(
        after.auth_counts == before.auth_counts
        and after.auth_fingerprint == before.auth_fingerprint,
        "Authentication rows changed.",
    )
    require(after.cart_counts == EMPTY_CART_COUNTS, "New cart tables are not empty.")


def verify_test_checkpoint(test_url: URL) -> None:
    """Never promote a migration if the approved isolated checkpoint changed."""
    snapshot = inspect_test_read_only(test_url)
    require(snapshot.revision == CART_REVISION, "Isolated cart revision is not ready.")
    require(
        snapshot.fingerprint == VERIFIED_CATALOG_FINGERPRINT,
        "Isolated catalog fingerprint differs.",
    )
    print("[PASS] Isolated cart schema, catalog and empty test records verified.")


def upgrade_atomic(targets: Targets, before: MainSnapshot) -> None:
    """Apply and check cart DDL in one explicit transaction on main."""
    require(
        approved_targets() == targets, "Database configuration changed after approval."
    )
    require(before.revision == AUTH_REVISION, "Unexpected pre-upgrade revision.")
    verify_test_checkpoint(targets.test)
    # Check targets again after the separate isolated verification.
    require(
        approved_targets() == targets, "Database configuration changed after approval."
    )
    engine = new_engine(targets.main)
    try:
        with engine.begin() as connection:
            set_local_limits(connection)
            connection.execute(
                text("LOCK TABLE public.alembic_version IN ACCESS EXCLUSIVE MODE")
            )
            locked = ", ".join(
                f'public."{name}"' for name in sorted(BASE_TABLES - {"alembic_version"})
            )
            connection.execute(text(f"LOCK TABLE {locked} IN SHARE ROW EXCLUSIVE MODE"))
            require(
                inspect_snapshot(connection) == before,
                "Main state changed since preflight. Run preflight again.",
            )
            check_schema(connection, AUTH_REVISION)
            config = migration_config(connection)
            command.upgrade(config, CART_REVISION)
            after = inspect_snapshot(connection)
            require_preserved(before, after)
            check_schema(connection, CART_REVISION)
            print(
                "[PASS] Catalog, authentication rows and schema verified before commit."
            )
        print("[PASS] Main cart migration transaction committed.")
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("verify", "preflight", "upgrade"),
        nargs="?",
        default="verify",
    )
    args = parser.parse_args(argv)
    try:
        targets = approved_targets()
        print("=== MAIN CART DATABASE ===")
        print(f"Main target: {MAIN_HOST}")
        print(f"Isolated test target: {TEST_HOST}")
        if args.action in {"preflight", "upgrade"}:
            print("\n--- Isolated test checkpoint (read only) ---")
            verify_test_checkpoint(targets.test)
        print("\n--- Main state (read only) ---")
        before = inspect_main_read_only(targets.main)
        if args.action == "verify":
            print("[SUCCESS] Main read-only verification completed.")
            return 0

        require(before.revision == AUTH_REVISION, "Cart migration is already applied.")
        print(f"Plan: {AUTH_REVISION} -> {CART_REVISION}")
        print(
            "Create carts and cart_items. Preserve all existing catalog and auth rows."
        )
        print("Stop application writers and verify a recovery point before approval.")
        if args.action == "preflight":
            print("[SUCCESS] Main migration preflight completed. No writes performed.")
            print("The migration is pending separate approval.")
            return 0

        if (
            input(f"Type {APPROVAL} to approve the MAIN database upgrade: ").strip()
            != APPROVAL
        ):
            print("[CANCELLED] No main migration was executed.")
            return 1

        upgrade_atomic(targets, before)
        require(
            approved_targets() == targets,
            "Database configuration changed before committed-state verification.",
        )
        print("\n--- Main committed state (read only) ---")
        committed = inspect_main_read_only(targets.main)
        require_preserved(before, committed)
        print("[SUCCESS] Main cart migration and committed-state verification passed.")
        return 0
    except CartMigrationGuardError as exc:
        print(f"[BLOCKED] {exc}")
    except Exception as exc:
        # Raw exceptions can contain credentials, SQL or private data.
        print(f"[FAILED] Main cart migration check encountered {type(exc).__name__}.")
    print("Run the read-only verify command before any retry. Do not downgrade.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
