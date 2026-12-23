"""Explicitly guarded additive order migration for isolated or main PostgreSQL."""

import argparse
import hashlib
from dataclasses import dataclass, field

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, UniqueConstraint, inspect, text
from sqlalchemy.engine import URL, Connection

from backend.app.db.base import Base
from backend.scripts.migrate_cart_main import approved_targets, new_engine
from backend.scripts.migrate_cart_test import (
    BASE_TABLES,
    VERIFIED_CATALOG_FINGERPRINT,
    CartMigrationGuardError,
    catalog_digest,
    require,
    set_local_limits,
)
from backend.scripts.verify_auth_database import (
    AUTH_TABLES,
    CART_REVISION,
    CART_TABLES,
    EXPECTED_COUNTS,
    EXPECTED_DATABASE,
    EXPECTED_MANIFEST,
    PROJECT_ROOT,
)

ORDER_REVISION = "c8f5a3d20b71"
ORDER_TABLES = {"order_confirmations", "orders", "order_items", "order_events"}
PARENT_TABLES = BASE_TABLES | CART_TABLES
PRESERVED_TABLES = AUTH_TABLES | CART_TABLES
EMPTY_ORDERS = tuple((table, 0) for table in sorted(ORDER_TABLES))


@dataclass(frozen=True)
class Snapshot:
    revision: str
    catalog_fingerprint: str
    preserved_counts: tuple[tuple[str, int], ...]
    preserved_fingerprint: str = field(repr=False)
    order_counts: tuple[tuple[str, int], ...]


def migration_config(connection: Connection) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "alembic"))
    script = ScriptDirectory.from_config(config)
    require(
        script.get_current_head() == ORDER_REVISION, "Unexpected local migration head."
    )
    require(
        script.get_revision(ORDER_REVISION).down_revision == CART_REVISION,
        "Unexpected order migration parent.",
    )
    config.attributes["connection"] = connection
    return config


def parent_metadata() -> MetaData:
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    for table in Base.metadata.sorted_tables:
        if table.name not in ORDER_TABLES:
            table.to_metadata(metadata)
    require(
        set(metadata.tables) == PARENT_TABLES - {"alembic_version"},
        "Unexpected parent metadata.",
    )
    cart = metadata.tables["carts"]
    matching = [
        constraint
        for constraint in cart.constraints
        if isinstance(constraint, UniqueConstraint)
        and constraint.name == "uq_carts_id_user_id"
    ]
    require(len(matching) == 1, "Unexpected cart ownership key.")
    cart.constraints.remove(matching[0])
    return metadata


def check_schema(connection: Connection, revision: str) -> None:
    config = migration_config(connection)
    if revision == ORDER_REVISION:
        command.check(config)
    else:
        require(revision == CART_REVISION, "Unsupported migration revision.")
        context = MigrationContext.configure(
            connection, opts={"compare_type": True, "compare_server_default": True}
        )
        require(
            not compare_metadata(context, parent_metadata()),
            "Parent schema drift detected.",
        )
    print("[PASS] Expected SQLAlchemy/Alembic schema.")


def _counts_and_digest(connection: Connection):
    counts = []
    digest = hashlib.sha256()
    for table in sorted(PRESERVED_TABLES):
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


def inspect_snapshot(connection: Connection, *, isolated: bool) -> Snapshot:
    require(
        connection.execute(text("SELECT current_database()")).scalar_one()
        == EXPECTED_DATABASE,
        "Unexpected database.",
    )
    require(
        connection.execute(text("SELECT current_user")).scalar_one() == "neondb_owner",
        "Unexpected database role.",
    )
    revisions = (
        connection.execute(text("SELECT version_num FROM public.alembic_version"))
        .scalars()
        .all()
    )
    require(len(revisions) == 1, "Unexpected revision count.")
    revision = revisions[0]
    require(
        revision in {CART_REVISION, ORDER_REVISION}, "Unexpected database revision."
    )
    expected = PARENT_TABLES | (ORDER_TABLES if revision == ORDER_REVISION else set())
    require(
        set(inspect(connection).get_table_names(schema="public")) == expected,
        "Unexpected database table set.",
    )
    print(f"Migration revision: {revision}; {len(expected)} public tables")
    for table, expected_count in sorted(EXPECTED_COUNTS.items()):
        count = connection.execute(
            text(f'SELECT COUNT(*) FROM public."{table}"')
        ).scalar_one()
        require(count == expected_count, f"Unexpected {table} count.")
        print(f"[PASS] {table}: {count} records")
    batch = connection.execute(
        text("SELECT manifest_hash, status FROM public.ingestion_batches")
    ).one()
    require(
        tuple(batch) == (EXPECTED_MANIFEST, "complete"), "Catalog manifest mismatch."
    )
    fingerprint = catalog_digest(connection)
    require(
        fingerprint == VERIFIED_CATALOG_FINGERPRINT, "Catalog fingerprint mismatch."
    )
    print(f"[PASS] Catalog fingerprint: {fingerprint}")
    counts, preserved = _counts_and_digest(connection)
    orders = ()
    if revision == ORDER_REVISION:
        orders = tuple(
            (
                table,
                connection.execute(
                    text(f'SELECT COUNT(*) FROM public."{table}"')
                ).scalar_one(),
            )
            for table in sorted(ORDER_TABLES)
        )
        for table, count in orders:
            print(f"[PASS] {table}: {count} records")
    if isolated:
        require(all(count == 0 for _, count in counts + orders), "Test records remain.")
    return Snapshot(revision, fingerprint, counts, preserved, orders)


def _url(target: str) -> URL:
    require(target in {"test", "main"}, "Unapproved target.")
    targets = approved_targets()
    return targets.test if target == "test" else targets.main


def verify(target: str, url: URL) -> Snapshot:
    require(_url(target) == url, "Database configuration changed.")
    engine = new_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            set_local_limits(connection)
            state = inspect_snapshot(connection, isolated=target == "test")
            check_schema(connection, state.revision)
            return state
    finally:
        engine.dispose()


def require_preserved(before: Snapshot, after: Snapshot) -> None:
    require(before.revision == CART_REVISION, "Unexpected source revision.")
    require(after.revision == ORDER_REVISION, "Unexpected destination revision.")
    require(after.catalog_fingerprint == before.catalog_fingerprint, "Catalog changed.")
    require(
        after.preserved_counts == before.preserved_counts
        and after.preserved_fingerprint == before.preserved_fingerprint,
        "Authentication or cart records changed.",
    )
    require(after.order_counts == EMPTY_ORDERS, "New order tables are not empty.")


def _verify_isolated_checkpoint() -> None:
    state = verify("test", _url("test"))
    require(state.revision == ORDER_REVISION, "Isolated order migration is pending.")


def upgrade(target: str, url: URL, before: Snapshot) -> None:
    require(before.revision == CART_REVISION, "Order migration is already applied.")
    if target == "main":
        _verify_isolated_checkpoint()
    require(_url(target) == url, "Database configuration changed after approval.")
    engine = new_engine(url)
    try:
        with engine.begin() as connection:
            set_local_limits(connection)
            connection.execute(
                text("LOCK TABLE public.alembic_version IN ACCESS EXCLUSIVE MODE")
            )
            locked = ", ".join(
                f'public."{table}"'
                for table in sorted(PARENT_TABLES - {"alembic_version"})
            )
            connection.execute(text(f"LOCK TABLE {locked} IN SHARE ROW EXCLUSIVE MODE"))
            require(
                inspect_snapshot(connection, isolated=target == "test") == before,
                "Database state changed since preflight.",
            )
            check_schema(connection, CART_REVISION)
            command.upgrade(migration_config(connection), ORDER_REVISION)
            after = inspect_snapshot(connection, isolated=target == "test")
            require_preserved(before, after)
            check_schema(connection, ORDER_REVISION)
            print("[PASS] All checks completed before commit.")
        print("[PASS] Migration transaction committed.")
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("test", "main"), required=True)
    parser.add_argument("action", choices=("verify", "preflight", "upgrade"))
    args = parser.parse_args(argv)
    try:
        url = _url(args.target)
        print(f"Target: {args.target} ({url.host})")
        if args.target == "main" and args.action != "verify":
            _verify_isolated_checkpoint()
        before = verify(args.target, url)
        if args.action == "verify":
            print("[SUCCESS] Read-only verification completed.")
            return 0
        require(before.revision == CART_REVISION, "Order migration is already applied.")
        print(f"Plan: {CART_REVISION} -> {ORDER_REVISION}")
        print("Add four order tables and the cart ownership constraint.")
        if args.target == "main":
            print("Stop application writers and verify a recovery branch first.")
            print("Proceed only after the isolated order regression passed.")
        if args.action == "preflight":
            print("[SUCCESS] Read-only preflight. No migration executed.")
            return 0
        phrase = f"MIGRATE-ORDERS-{args.target.upper()}"
        if input(f"Type {phrase} to approve: ").strip() != phrase:
            print("[CANCELLED] No migration executed.")
            return 1
        upgrade(args.target, url, before)
        require_preserved(before, verify(args.target, url))
        print("[SUCCESS] Order migration and committed-state verification passed.")
        return 0
    except CartMigrationGuardError as exc:
        print(f"[BLOCKED] {exc}")
    except Exception as exc:
        print(f"[FAILED] Order database check encountered {type(exc).__name__}.")
    print("Run read-only verify before retrying. Never downgrade automatically.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
