"""Unit tests for catalog ingestion and transaction orchestration."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from backend.app.datasets import ingestion
from backend.app.datasets.discovery import REQUIRED_FILES
from backend.app.datasets.ingestion import (
    INSERT_BATCH_SIZE,
    CatalogIngestionError,
    IngestionResult,
    bulk_insert,
    expected_counts,
    ingest_catalog,
    ingest_in_transaction,
    validate_manifest,
    verify_catalog,
    verify_rows,
)
from backend.app.datasets.preparation import PreparedDataset
from backend.app.datasets.transformation import (
    DatasetTransformationError,
    build_manifest,
    transform_catalog,
)
from backend.app.models import (
    Allergen,
    Dish,
    DishAllergen,
    Restaurant,
)


@pytest.fixture
def prepared():
    records = {
        "restaurants": [
            {
                "id": "R001",
                "name": "Synthetic Restaurant",
                "city": "Bengaluru",
                "cuisine": "South Indian",
                "description": "Synthetic description",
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
                "id": "D0001",
                "restaurant_id": "R001",
                "name": "Synthetic Dish",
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
def session():
    result = MagicMock()

    result.in_transaction.return_value = True
    result.get_bind.return_value.dialect.name = "postgresql"

    result.execute.return_value.scalar_one_or_none.return_value = None

    return result


@pytest.fixture
def completed_batch(prepared):
    return SimpleNamespace(
        id=uuid4(),
        source_name="twiggy_genie",
        source_version="v1",
        manifest_hash=prepared.manifest_hash,
        manifest=deepcopy(prepared.manifest),
        status="complete",
        completed_at=object(),
        restaurant_count=1,
        dish_count=1,
        intent_count=0,
    )


def test_expected_counts(prepared):
    assert expected_counts(prepared) == {
        "ingestion_batches": 1,
        "restaurants": 1,
        "dishes": 1,
        "allergens": 2,
        "dish_allergens": 2,
    }


def test_valid_manifest(prepared):
    validate_manifest(prepared)


def test_invalid_manifest_hash(prepared):
    invalid = replace(
        prepared,
        manifest_hash="b" * 64,
    )

    with pytest.raises(CatalogIngestionError):
        validate_manifest(invalid)


def test_modified_manifest(prepared):
    manifest = deepcopy(prepared.manifest)
    manifest["files"]["dishes.json"]["bytes"] += 1

    invalid = replace(
        prepared,
        manifest=manifest,
    )

    with pytest.raises(CatalogIngestionError):
        validate_manifest(invalid)


def test_missing_manifest_files(prepared):
    invalid = replace(
        prepared,
        manifest={},
    )

    with pytest.raises(CatalogIngestionError):
        validate_manifest(invalid)


def test_invalid_fingerprint(prepared):
    manifest = deepcopy(prepared.manifest)
    manifest["files"]["dishes.json"]["sha256"] = "invalid"

    invalid = replace(
        prepared,
        manifest=manifest,
    )

    with pytest.raises(DatasetTransformationError):
        validate_manifest(invalid)


@pytest.mark.parametrize(
    ("size", "expected_batches"),
    [
        (0, 0),
        (1, 1),
        (INSERT_BATCH_SIZE, 1),
        (INSERT_BATCH_SIZE + 1, 2),
        (INSERT_BATCH_SIZE * 2 + 1, 3),
    ],
)
def test_bulk_insert_batch_sizes(session, size, expected_batches):
    rows = [{"id": f"allergen_{index}"} for index in range(size)]

    bulk_insert(session, Allergen, rows)

    assert session.execute.call_count == expected_batches

    inserted = []

    for call in session.execute.call_args_list:
        chunk = call.args[1]

        assert len(chunk) <= INSERT_BATCH_SIZE

        inserted.extend(chunk)

    assert inserted == rows

    session.commit.assert_not_called()


def test_bulk_insert_propagates_failure(session):
    session.execute.side_effect = RuntimeError("Synthetic database failure")

    with pytest.raises(RuntimeError):
        bulk_insert(
            session,
            Allergen,
            [{"id": "dairy"}],
        )

    session.commit.assert_not_called()


def test_verify_matching_rows(session):
    rows = [
        {"id": "dairy"},
        {"id": "gluten"},
    ]

    session.execute.return_value.mappings.return_value = rows

    verify_rows(
        session,
        Allergen,
        rows,
        ("id",),
    )


def test_verify_rows_rejects_modified_values(session):
    session.execute.return_value.mappings.return_value = [
        {"id": "soy"},
    ]

    with pytest.raises(
        CatalogIngestionError,
        match="verification failed",
    ):
        verify_rows(
            session,
            Allergen,
            [{"id": "dairy"}],
            ("id",),
        )


def test_verify_rows_rejects_missing_records(session):
    session.execute.return_value.mappings.return_value = []

    with pytest.raises(CatalogIngestionError):
        verify_rows(
            session,
            Allergen,
            [{"id": "dairy"}],
            ("id",),
        )


def test_verify_rows_rejects_extra_records(session):
    session.execute.return_value.mappings.return_value = [
        {"id": "dairy"},
        {"id": "soy"},
    ]

    with pytest.raises(CatalogIngestionError):
        verify_rows(
            session,
            Allergen,
            [{"id": "dairy"}],
            ("id",),
        )


def test_catalog_count_mismatch(session, prepared, monkeypatch):
    monkeypatch.setattr(
        ingestion,
        "catalog_counts",
        lambda _: {"restaurants": 999},
    )

    with pytest.raises(
        CatalogIngestionError,
        match="counts",
    ):
        verify_catalog(
            session,
            prepared,
            uuid4(),
        )


def test_missing_batch(session, prepared, monkeypatch):
    monkeypatch.setattr(
        ingestion,
        "catalog_counts",
        lambda _: expected_counts(prepared),
    )

    session.get.return_value = None

    with pytest.raises(
        CatalogIngestionError,
        match="batch is missing",
    ):
        verify_catalog(
            session,
            prepared,
            uuid4(),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_name", "wrong_source"),
        ("source_version", "v999"),
        ("manifest_hash", "b" * 64),
        ("manifest", {}),
        ("status", "loading"),
        ("completed_at", None),
        ("restaurant_count", 999),
        ("dish_count", 999),
        ("intent_count", 999),
    ],
)
def test_invalid_batch_metadata(
    session,
    prepared,
    completed_batch,
    monkeypatch,
    field,
    value,
):
    monkeypatch.setattr(
        ingestion,
        "catalog_counts",
        lambda _: expected_counts(prepared),
    )

    setattr(completed_batch, field, value)

    session.get.return_value = completed_batch

    with pytest.raises(
        CatalogIngestionError,
        match="metadata verification",
    ):
        verify_catalog(
            session,
            prepared,
            completed_batch.id,
        )


def test_successful_catalog_verification(
    session,
    prepared,
    completed_batch,
    monkeypatch,
):
    monkeypatch.setattr(
        ingestion,
        "catalog_counts",
        lambda _: expected_counts(prepared),
    )

    verifier = MagicMock()

    monkeypatch.setattr(
        ingestion,
        "verify_rows",
        verifier,
    )

    session.get.return_value = completed_batch

    result = verify_catalog(
        session,
        prepared,
        completed_batch.id,
    )

    assert result == expected_counts(prepared)

    assert verifier.call_count == 4

    models = [call.args[1] for call in verifier.call_args_list]

    assert models == [
        Restaurant,
        Dish,
        Allergen,
        DishAllergen,
    ]

    restaurant_rows = verifier.call_args_list[0].args[2]

    dish_rows = verifier.call_args_list[1].args[2]

    assert restaurant_rows[0]["source_batch_id"] == (completed_batch.id)

    assert dish_rows[0]["source_batch_id"] == (completed_batch.id)


def test_ingestion_requires_transaction(session, prepared):
    session.in_transaction.return_value = False

    with pytest.raises(
        CatalogIngestionError,
        match="active database transaction",
    ):
        ingest_in_transaction(
            session,
            prepared,
        )

    session.execute.assert_not_called()


def test_ingestion_requires_postgresql(session, prepared):
    session.get_bind.return_value.dialect.name = "sqlite"

    with pytest.raises(
        CatalogIngestionError,
        match="requires PostgreSQL",
    ):
        ingest_in_transaction(
            session,
            prepared,
        )

    session.execute.assert_not_called()


def test_tampered_manifest_blocks_database_access(session, prepared):
    invalid = replace(
        prepared,
        manifest_hash="b" * 64,
    )

    with pytest.raises(CatalogIngestionError):
        ingest_in_transaction(
            session,
            invalid,
        )

    session.execute.assert_not_called()


def test_existing_incomplete_batch_rejected(session, prepared, completed_batch):
    completed_batch.status = "loading"

    session.execute.return_value.scalar_one_or_none.return_value = completed_batch

    with pytest.raises(
        CatalogIngestionError,
        match="not complete",
    ):
        ingest_in_transaction(
            session,
            prepared,
        )

    session.add.assert_not_called()


def test_existing_catalog_is_not_overwritten(session, prepared, monkeypatch):
    monkeypatch.setattr(
        ingestion,
        "catalog_counts",
        lambda _: {"restaurants": 1},
    )

    with pytest.raises(
        CatalogIngestionError,
        match="Automatic replacement is disabled",
    ):
        ingest_in_transaction(
            session,
            prepared,
        )

    session.add.assert_not_called()


def test_existing_manifest_is_idempotent(
    session,
    prepared,
    completed_batch,
    monkeypatch,
):
    session.execute.return_value.scalar_one_or_none.return_value = completed_batch

    verifier = MagicMock(return_value=expected_counts(prepared))

    monkeypatch.setattr(
        ingestion,
        "verify_catalog",
        verifier,
    )

    result = ingest_in_transaction(
        session,
        prepared,
    )

    assert result.status == "already_imported"
    assert result.batch_id == completed_batch.id

    verifier.assert_called_once_with(
        session,
        prepared,
        completed_batch.id,
    )

    session.add.assert_not_called()
    session.commit.assert_not_called()


def test_new_catalog_insertion(session, prepared, monkeypatch):
    monkeypatch.setattr(
        ingestion,
        "catalog_counts",
        lambda _: {},
    )

    inserter = MagicMock()

    monkeypatch.setattr(
        ingestion,
        "bulk_insert",
        inserter,
    )

    verifier = MagicMock(return_value=expected_counts(prepared))

    monkeypatch.setattr(
        ingestion,
        "verify_catalog",
        verifier,
    )

    result = ingest_in_transaction(
        session,
        prepared,
    )

    assert result.status == "imported"
    assert result.manifest_hash == (prepared.manifest_hash)

    first_statement = session.execute.call_args_list[0]

    assert "pg_advisory_xact_lock" in str(first_statement.args[0])

    assert first_statement.args[1] == {"lock_id": ingestion.CATALOG_LOCK_ID}

    batch = session.add.call_args.args[0]

    assert batch.id == result.batch_id
    assert batch.status == "complete"
    assert batch.restaurant_count == 1
    assert batch.dish_count == 1
    assert batch.completed_at is not None

    assert inserter.call_count == 4

    assert [call.args[1] for call in inserter.call_args_list] == [
        Restaurant,
        Dish,
        Allergen,
        DishAllergen,
    ]

    assert session.flush.call_count == 2

    verifier.assert_called_once_with(
        session,
        prepared,
        result.batch_id,
    )

    session.commit.assert_not_called()


def test_ingestion_wrapper_success(session, prepared, monkeypatch):
    events = []

    @contextmanager
    def transaction():
        events.append("begin")
        yield session
        events.append("commit")

    database = SimpleNamespace(transaction=transaction)

    expected = IngestionResult(
        status="imported",
        batch_id=uuid4(),
        manifest_hash=prepared.manifest_hash,
        counts=expected_counts(prepared),
    )

    monkeypatch.setattr(
        ingestion,
        "ingest_in_transaction",
        lambda *_: expected,
    )

    assert (
        ingest_catalog(
            database,
            prepared,
        )
        == expected
    )

    assert events == ["begin", "commit"]


def test_ingestion_wrapper_propagates_failure(session, prepared, monkeypatch):
    events = []

    @contextmanager
    def transaction():
        events.append("begin")

        try:
            yield session
        except Exception:
            events.append("rollback")
            raise
        else:
            events.append("commit")

    database = SimpleNamespace(transaction=transaction)

    def fail(*args):
        raise CatalogIngestionError("Synthetic ingestion failure")

    monkeypatch.setattr(
        ingestion,
        "ingest_in_transaction",
        fail,
    )

    with pytest.raises(CatalogIngestionError):
        ingest_catalog(
            database,
            prepared,
        )

    assert events == ["begin", "rollback"]


def test_commit_failure_is_not_reported_as_success(session, prepared, monkeypatch):
    @contextmanager
    def transaction():
        yield session
        raise RuntimeError("Synthetic commit failure")

    database = SimpleNamespace(transaction=transaction)

    expected = IngestionResult(
        status="imported",
        batch_id=uuid4(),
        manifest_hash=prepared.manifest_hash,
        counts=expected_counts(prepared),
    )

    monkeypatch.setattr(
        ingestion,
        "ingest_in_transaction",
        lambda *_: expected,
    )

    with pytest.raises(
        RuntimeError,
        match="commit failure",
    ):
        ingest_catalog(
            database,
            prepared,
        )
