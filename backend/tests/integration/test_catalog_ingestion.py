"""Live PostgreSQL tests for atomic catalog ingestion."""

from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.datasets import ingestion
from backend.app.datasets.discovery import REQUIRED_FILES
from backend.app.datasets.ingestion import (
    CatalogIngestionError,
    catalog_counts,
    expected_counts,
    ingest_in_transaction,
    verify_catalog,
)
from backend.app.datasets.preparation import PreparedDataset
from backend.app.datasets.transformation import (
    build_manifest,
    transform_catalog,
)
from backend.app.models import (
    Dish,
    DishAllergen,
)


@pytest.fixture
def prepared():
    """Create a small synthetic catalog."""
    records = {
        "restaurants": [
            {
                "id": "TEST-R001",
                "name": "Integration Restaurant",
                "city": "Bengaluru",
                "cuisine": "South Indian",
                "description": "Synthetic restaurant",
                "lat": 12.9716,
                "lng": 77.5946,
                "rating": 4.2,
                "open_hours": "10:00-23:00",
                "is_open": True,
                "price_band": 2,
            }
        ],
        "dishes": [
            {
                "id": "TEST-D001",
                "restaurant_id": "TEST-R001",
                "name": "Integration Dish",
                "veg_type": "veg",
                "jain_friendly": True,
                "spice_level": 0,
                "allergens": ["dairy", "gluten"],
                "price": 149.99,
                "prep_minutes": 15,
                "rating": 4.3,
            }
        ],
        "intents": [],
    }

    fingerprints = {
        name: {
            "sha256": "a" * 64,
            "bytes": 100,
        }
        for name in REQUIRED_FILES
    }

    manifest, digest = build_manifest(fingerprints)

    return PreparedDataset(
        catalog=transform_catalog(records),
        manifest=manifest,
        manifest_hash=digest,
        warnings=(),
    )


@pytest.fixture
def catalog_session(db_connection):
    """Bind ORM operations to a rollback-only test connection."""
    with Session(
        bind=db_connection,
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    ) as session:
        with session.begin():
            counts = catalog_counts(session)

            assert not any(counts.values()), "Integration catalog must be empty."

            yield session


def test_initial_ingestion(catalog_session, prepared):
    result = ingest_in_transaction(
        catalog_session,
        prepared,
    )

    assert result.status == "imported"

    assert result.counts == expected_counts(prepared)

    assert catalog_counts(catalog_session) == expected_counts(prepared)

    dish = catalog_session.get(
        Dish,
        "TEST-D001",
    )

    assert dish is not None
    assert dish.price_paise == 14999
    assert dish.spice_level == 0
    assert dish.veg_type == "veg"
    assert dish.allergen_metadata_status == "known"


def test_repeated_ingestion_is_idempotent(catalog_session, prepared):
    first = ingest_in_transaction(
        catalog_session,
        prepared,
    )

    second = ingest_in_transaction(
        catalog_session,
        prepared,
    )

    assert first.status == "imported"
    assert second.status == "already_imported"

    assert first.batch_id == second.batch_id
    assert first.counts == second.counts

    assert catalog_counts(catalog_session) == expected_counts(prepared)


def test_different_manifest_rejected(catalog_session, prepared):
    ingest_in_transaction(
        catalog_session,
        prepared,
    )

    fingerprints = deepcopy(prepared.manifest["files"])

    fingerprints["dishes.json"]["sha256"] = "b" * 64

    manifest, digest = build_manifest(fingerprints)

    changed = replace(
        prepared,
        manifest=manifest,
        manifest_hash=digest,
    )

    with pytest.raises(
        CatalogIngestionError,
        match="Automatic replacement is disabled",
    ):
        ingest_in_transaction(
            catalog_session,
            changed,
        )

    assert catalog_counts(catalog_session) == expected_counts(prepared)


def test_modified_price_detected(catalog_session, prepared):
    result = ingest_in_transaction(
        catalog_session,
        prepared,
    )

    catalog_session.execute(
        update(Dish).where(Dish.id == "TEST-D001").values(price_paise=99999)
    )

    with pytest.raises(
        CatalogIngestionError,
        match="verification failed for dishes",
    ):
        verify_catalog(
            catalog_session,
            prepared,
            result.batch_id,
        )


def test_missing_allergen_mapping_detected(catalog_session, prepared):
    result = ingest_in_transaction(
        catalog_session,
        prepared,
    )

    catalog_session.execute(
        delete(DishAllergen).where(
            DishAllergen.dish_id == "TEST-D001",
            DishAllergen.allergen_id == "dairy",
        )
    )

    with pytest.raises(
        CatalogIngestionError,
        match="counts",
    ):
        verify_catalog(
            catalog_session,
            prepared,
            result.batch_id,
        )


def test_modified_allergen_mapping_detected(catalog_session, prepared):
    from backend.app.models import Allergen

    result = ingest_in_transaction(
        catalog_session,
        prepared,
    )

    catalog_session.execute(
        delete(DishAllergen).where(
            DishAllergen.dish_id == "TEST-D001",
            DishAllergen.allergen_id == "gluten",
        )
    )

    catalog_session.execute(delete(Allergen).where(Allergen.id == "gluten"))

    catalog_session.add(Allergen(id="soy"))

    catalog_session.flush()

    catalog_session.add(
        DishAllergen(
            dish_id="TEST-D001",
            allergen_id="soy",
        )
    )

    catalog_session.flush()

    assert catalog_counts(catalog_session) == expected_counts(prepared)

    with pytest.raises(CatalogIngestionError):
        verify_catalog(
            catalog_session,
            prepared,
            result.batch_id,
        )


def test_mid_ingestion_failure_rolls_back(
    catalog_session,
    prepared,
    monkeypatch,
):
    original_insert = ingestion.bulk_insert

    def failing_insert(session, model, rows):
        if model is Dish:
            raise RuntimeError("Injected ingestion failure")

        return original_insert(
            session,
            model,
            rows,
        )

    monkeypatch.setattr(
        ingestion,
        "bulk_insert",
        failing_insert,
    )

    with pytest.raises(
        RuntimeError,
        match="Injected ingestion failure",
    ):
        with catalog_session.begin_nested():
            ingest_in_transaction(
                catalog_session,
                prepared,
            )

    assert not any(catalog_counts(catalog_session).values())


def test_invalid_foreign_key_rolls_back(catalog_session, prepared):
    dishes = [dict(row) for row in prepared.catalog.dishes]

    dishes[0]["restaurant_id"] = "MISSING-RESTAURANT"

    invalid_catalog = replace(
        prepared.catalog,
        dishes=tuple(dishes),
    )

    invalid = replace(
        prepared,
        catalog=invalid_catalog,
    )

    with pytest.raises(IntegrityError):
        with catalog_session.begin_nested():
            ingest_in_transaction(
                catalog_session,
                invalid,
            )

    assert not any(catalog_counts(catalog_session).values())


def test_retry_after_failure(catalog_session, prepared):
    invalid_dishes = [dict(row) for row in prepared.catalog.dishes]

    invalid_dishes[0]["price_paise"] = -100

    invalid = replace(
        prepared,
        catalog=replace(
            prepared.catalog,
            dishes=tuple(invalid_dishes),
        ),
    )

    with pytest.raises(IntegrityError):
        with catalog_session.begin_nested():
            ingest_in_transaction(
                catalog_session,
                invalid,
            )

    assert not any(catalog_counts(catalog_session).values())

    result = ingest_in_transaction(
        catalog_session,
        prepared,
    )

    assert result.status == "imported"

    assert result.counts == expected_counts(prepared)


def test_wrong_batch_id_rejected(catalog_session, prepared):
    ingest_in_transaction(
        catalog_session,
        prepared,
    )

    with pytest.raises(
        CatalogIngestionError,
        match="batch is missing",
    ):
        verify_catalog(
            catalog_session,
            prepared,
            uuid4(),
        )
