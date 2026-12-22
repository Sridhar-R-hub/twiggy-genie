"""Atomic and idempotent PostgreSQL catalog ingestion."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, text
from sqlalchemy.orm import Session

from backend.app.datasets.preparation import PreparedDataset
from backend.app.datasets.transformation import (
    SOURCE_NAME,
    SOURCE_VERSION,
    build_manifest,
)
from backend.app.db.session import DatabaseManager
from backend.app.models import (
    Allergen,
    Dish,
    DishAllergen,
    IngestionBatch,
    Restaurant,
)

# Stable application-specific PostgreSQL advisory lock.
CATALOG_LOCK_ID = 7_184_921_305

INSERT_BATCH_SIZE = 500


class CatalogIngestionError(RuntimeError):
    """Catalog ingestion cannot safely proceed."""


@dataclass(frozen=True)
class IngestionResult:
    """Result of a successfully committed ingestion transaction."""

    status: Literal["imported", "already_imported"]
    batch_id: UUID
    manifest_hash: str
    counts: dict[str, int]


def catalog_counts(session: Session) -> dict[str, int]:
    """Count records in all catalog tables."""
    models = {
        "ingestion_batches": IngestionBatch,
        "restaurants": Restaurant,
        "dishes": Dish,
        "allergens": Allergen,
        "dish_allergens": DishAllergen,
    }

    return {
        name: session.execute(select(func.count()).select_from(model)).scalar_one()
        for name, model in models.items()
    }


def expected_counts(
    prepared: PreparedDataset,
) -> dict[str, int]:
    """Return expected persistent record counts."""
    counts = prepared.catalog.counts

    return {
        "ingestion_batches": 1,
        "restaurants": counts["restaurants"],
        "dishes": counts["dishes"],
        "allergens": counts["allergens"],
        "dish_allergens": counts["dish_allergens"],
    }


def validate_manifest(prepared: PreparedDataset) -> None:
    """Verify the supplied manifest before database operations."""
    files = prepared.manifest.get("files")

    if not isinstance(files, dict):
        raise CatalogIngestionError("Prepared dataset manifest is invalid.")

    manifest, digest = build_manifest(files)

    if manifest != prepared.manifest or digest != prepared.manifest_hash:
        raise CatalogIngestionError(
            "Prepared dataset manifest does not match its hash."
        )


def bulk_insert(
    session: Session,
    model: Any,
    rows: list[dict[str, Any]],
) -> None:
    """Insert bounded batches without committing independently."""
    for start in range(0, len(rows), INSERT_BATCH_SIZE):
        chunk = rows[start : start + INSERT_BATCH_SIZE]

        session.execute(insert(model), chunk)


def verify_rows(
    session: Session,
    model: Any,
    expected: list[dict[str, Any]],
    order_by: tuple[str, ...],
) -> None:
    """Compare persistent column values with prepared source values."""
    if not expected:
        return

    columns = tuple(expected[0])

    statement = select(*(getattr(model, column) for column in columns)).order_by(
        *(getattr(model, column) for column in order_by)
    )

    actual = [dict(row) for row in session.execute(statement).mappings()]

    ordered_expected = sorted(
        expected,
        key=lambda row: tuple(row[column] for column in order_by),
    )

    if actual != ordered_expected:
        raise CatalogIngestionError(
            f"Catalog verification failed for {model.__tablename__}."
        )


def verify_catalog(
    session: Session,
    prepared: PreparedDataset,
    batch_id: UUID,
) -> dict[str, int]:
    """Verify catalog counts, provenance and stored values."""
    actual_counts = catalog_counts(session)

    if actual_counts != expected_counts(prepared):
        raise CatalogIngestionError(
            "Persistent catalog counts do not match prepared data."
        )

    batch = session.get(IngestionBatch, batch_id)

    if batch is None:
        raise CatalogIngestionError("Ingestion batch is missing.")

    catalog = prepared.catalog

    if (
        batch.source_name != SOURCE_NAME
        or batch.source_version != SOURCE_VERSION
        or batch.manifest_hash != prepared.manifest_hash
        or batch.manifest != prepared.manifest
        or batch.status != "complete"
        or batch.completed_at is None
        or batch.restaurant_count != len(catalog.restaurants)
        or batch.dish_count != len(catalog.dishes)
        or batch.intent_count != catalog.intent_count
    ):
        raise CatalogIngestionError("Ingestion batch metadata verification failed.")

    restaurant_rows = [
        {**row, "source_batch_id": batch_id} for row in catalog.restaurants
    ]

    dish_rows = [{**row, "source_batch_id": batch_id} for row in catalog.dishes]

    verify_rows(
        session,
        Restaurant,
        restaurant_rows,
        ("id",),
    )

    verify_rows(
        session,
        Dish,
        dish_rows,
        ("id",),
    )

    verify_rows(
        session,
        Allergen,
        list(catalog.allergens),
        ("id",),
    )

    verify_rows(
        session,
        DishAllergen,
        list(catalog.dish_allergens),
        ("dish_id", "allergen_id"),
    )

    return actual_counts


def ingest_in_transaction(
    session: Session,
    prepared: PreparedDataset,
) -> IngestionResult:
    """Import within a caller-owned PostgreSQL transaction."""
    validate_manifest(prepared)

    if not session.in_transaction():
        raise CatalogIngestionError("An active database transaction is required.")

    if session.get_bind().dialect.name != "postgresql":
        raise CatalogIngestionError("Catalog ingestion requires PostgreSQL.")

    # Released automatically when the transaction ends.
    session.execute(
        text("SELECT pg_advisory_xact_lock(:lock_id)"),
        {"lock_id": CATALOG_LOCK_ID},
    )

    existing = session.execute(
        select(IngestionBatch).where(
            IngestionBatch.source_name == SOURCE_NAME,
            IngestionBatch.source_version == SOURCE_VERSION,
            IngestionBatch.manifest_hash == prepared.manifest_hash,
        )
    ).scalar_one_or_none()

    if existing is not None:
        if existing.status != "complete":
            raise CatalogIngestionError("Existing ingestion batch is not complete.")

        counts = verify_catalog(
            session,
            prepared,
            existing.id,
        )

        return IngestionResult(
            status="already_imported",
            batch_id=existing.id,
            manifest_hash=prepared.manifest_hash,
            counts=counts,
        )

    if any(catalog_counts(session).values()):
        raise CatalogIngestionError(
            "Catalog is not empty. Automatic replacement is disabled."
        )

    catalog = prepared.catalog
    batch_id = uuid4()

    batch = IngestionBatch(
        id=batch_id,
        source_name=SOURCE_NAME,
        source_version=SOURCE_VERSION,
        manifest_hash=prepared.manifest_hash,
        manifest=prepared.manifest,
        status="loading",
        restaurant_count=0,
        dish_count=0,
        intent_count=0,
        started_at=datetime.now(UTC),
    )

    session.add(batch)
    session.flush()

    bulk_insert(
        session,
        Restaurant,
        [{**row, "source_batch_id": batch_id} for row in catalog.restaurants],
    )

    bulk_insert(
        session,
        Dish,
        [{**row, "source_batch_id": batch_id} for row in catalog.dishes],
    )

    bulk_insert(
        session,
        Allergen,
        list(catalog.allergens),
    )

    bulk_insert(
        session,
        DishAllergen,
        list(catalog.dish_allergens),
    )

    batch.restaurant_count = len(catalog.restaurants)
    batch.dish_count = len(catalog.dishes)
    batch.intent_count = catalog.intent_count
    batch.status = "complete"
    batch.completed_at = datetime.now(UTC)

    session.flush()

    counts = verify_catalog(
        session,
        prepared,
        batch_id,
    )

    return IngestionResult(
        status="imported",
        batch_id=batch_id,
        manifest_hash=prepared.manifest_hash,
        counts=counts,
    )


def ingest_catalog(
    database: DatabaseManager,
    prepared: PreparedDataset,
) -> IngestionResult:
    """Commit the complete catalog or roll back every change."""
    with database.transaction() as session:
        result = ingest_in_transaction(
            session,
            prepared,
        )

    return result
