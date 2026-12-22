"""Verify catalog constraints against real PostgreSQL."""

from uuid import uuid4

import pytest
from sqlalchemy import delete, func, insert, select
from sqlalchemy.exc import IntegrityError

from backend.app.models import (
    Allergen,
    Dish,
    DishAllergen,
    IngestionBatch,
    Restaurant,
)


def create_batch(connection, **overrides):
    values = {
        "id": uuid4(),
        "source_name": "integration-test",
        "source_version": "1.0",
        "manifest_hash": uuid4().hex * 2,
        "manifest": {"synthetic": True},
        "status": "loading",
        "restaurant_count": 0,
        "dish_count": 0,
        "intent_count": 0,
    }
    values.update(overrides)

    connection.execute(insert(IngestionBatch).values(**values))

    return values


def create_restaurant(connection, batch_id, **overrides):
    values = {
        "id": f"TEST-R-{uuid4().hex}",
        "source_batch_id": batch_id,
        "name": "Integration Test Restaurant",
        "city": "Bengaluru",
        "cuisine": "South Indian",
        "description": "Synthetic restaurant",
        "latitude": 12.9716,
        "longitude": 77.5946,
        "rating": 4.2,
        "open_hours": "10:00-23:00",
        "is_open": True,
        "price_band": 2,
    }
    values.update(overrides)

    connection.execute(insert(Restaurant).values(**values))

    return values


def create_dish(
    connection,
    batch_id,
    restaurant_id,
    **overrides,
):
    values = {
        "id": f"TEST-D-{uuid4().hex}",
        "source_batch_id": batch_id,
        "restaurant_id": restaurant_id,
        "name": "Integration Test Dish",
        "veg_type": "veg",
        "jain_friendly": True,
        "spice_level": 0,
        "price_paise": 15000,
        "prep_minutes": 15,
        "rating": 4.3,
        "allergen_metadata_status": "known",
    }
    values.update(overrides)

    connection.execute(insert(Dish).values(**values))

    return values


def create_allergen(connection, allergen_id=None):
    allergen_id = allergen_id or f"test_{uuid4().hex}"

    connection.execute(insert(Allergen).values(id=allergen_id))

    return allergen_id


def create_mapping(connection, dish_id, allergen_id):
    connection.execute(
        insert(DishAllergen).values(
            dish_id=dish_id,
            allergen_id=allergen_id,
        )
    )


def assert_rejected(connection, operation, expected_sqlstate):
    """Use a savepoint to isolate expected database errors."""

    with pytest.raises(IntegrityError) as error:
        with connection.begin_nested():
            operation()

    assert error.value.orig.sqlstate == expected_sqlstate

    # Verify that the outer transaction remains usable.
    assert connection.execute(select(1)).scalar_one() == 1


@pytest.fixture
def catalog(db_connection):
    batch = create_batch(db_connection)

    restaurant = create_restaurant(
        db_connection,
        batch["id"],
    )

    dish = create_dish(
        db_connection,
        batch["id"],
        restaurant["id"],
    )

    allergen = create_allergen(db_connection)

    create_mapping(
        db_connection,
        dish["id"],
        allergen,
    )

    return {
        "batch": batch,
        "restaurant": restaurant,
        "dish": dish,
        "allergen": allergen,
    }


def test_valid_catalog_records(db_connection, catalog):
    result = (
        db_connection.execute(
            select(Dish.__table__).where(Dish.id == catalog["dish"]["id"])
        )
        .mappings()
        .one()
    )

    assert result["price_paise"] == 15000
    assert result["spice_level"] == 0
    assert result["veg_type"] == "veg"
    assert result["allergen_metadata_status"] == "known"


@pytest.mark.parametrize(
    "field,value",
    [
        ("manifest_hash", "invalid-hash"),
        ("restaurant_count", -1),
        ("dish_count", -1),
        ("intent_count", -1),
        ("status", "invalid"),
        ("status", "complete"),
        ("status", "failed"),
    ],
)
def test_invalid_ingestion_batch(
    db_connection,
    field,
    value,
):
    assert_rejected(
        db_connection,
        lambda: create_batch(
            db_connection,
            **{field: value},
        ),
        "23514",
    )


def test_duplicate_manifest(db_connection, catalog):
    batch = catalog["batch"]

    assert_rejected(
        db_connection,
        lambda: create_batch(
            db_connection,
            source_name=batch["source_name"],
            source_version=batch["source_version"],
            manifest_hash=batch["manifest_hash"],
        ),
        "23505",
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("latitude", 91),
        ("latitude", -91),
        ("longitude", 181),
        ("longitude", -181),
        ("price_band", 0),
        ("price_band", 5),
    ],
)
def test_invalid_restaurant(
    db_connection,
    catalog,
    field,
    value,
):
    assert_rejected(
        db_connection,
        lambda: create_restaurant(
            db_connection,
            catalog["batch"]["id"],
            **{field: value},
        ),
        "23514",
    )


def test_duplicate_restaurant_id(db_connection, catalog):
    assert_rejected(
        db_connection,
        lambda: create_restaurant(
            db_connection,
            catalog["batch"]["id"],
            id=catalog["restaurant"]["id"],
        ),
        "23505",
    )


def test_restaurant_requires_batch(db_connection):
    assert_rejected(
        db_connection,
        lambda: create_restaurant(
            db_connection,
            uuid4(),
        ),
        "23503",
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("price_paise", -100),
        ("price_paise", 0),
        ("veg_type", "invalid"),
        ("spice_level", -1),
        ("spice_level", 6),
        ("prep_minutes", 0),
        ("prep_minutes", -1),
        ("allergen_metadata_status", "invalid"),
    ],
)
def test_invalid_dish(
    db_connection,
    catalog,
    field,
    value,
):
    assert_rejected(
        db_connection,
        lambda: create_dish(
            db_connection,
            catalog["batch"]["id"],
            catalog["restaurant"]["id"],
            **{field: value},
        ),
        "23514",
    )


def test_duplicate_dish_id(db_connection, catalog):
    assert_rejected(
        db_connection,
        lambda: create_dish(
            db_connection,
            catalog["batch"]["id"],
            catalog["restaurant"]["id"],
            id=catalog["dish"]["id"],
        ),
        "23505",
    )


def test_dish_requires_restaurant(db_connection, catalog):
    assert_rejected(
        db_connection,
        lambda: create_dish(
            db_connection,
            catalog["batch"]["id"],
            f"MISSING-{uuid4().hex}",
        ),
        "23503",
    )


def test_dish_requires_batch(db_connection, catalog):
    assert_rejected(
        db_connection,
        lambda: create_dish(
            db_connection,
            uuid4(),
            catalog["restaurant"]["id"],
        ),
        "23503",
    )


@pytest.mark.parametrize("spice_level", [0, 1, 2, 3, 4, 5])
def test_valid_spice_levels(
    db_connection,
    catalog,
    spice_level,
):
    dish = create_dish(
        db_connection,
        catalog["batch"]["id"],
        catalog["restaurant"]["id"],
        spice_level=spice_level,
    )

    result = db_connection.execute(
        select(Dish.spice_level).where(Dish.id == dish["id"])
    ).scalar_one()

    assert result == spice_level


@pytest.mark.parametrize("veg_type", ["veg", "egg", "nonveg"])
def test_valid_diet_categories(
    db_connection,
    catalog,
    veg_type,
):
    dish = create_dish(
        db_connection,
        catalog["batch"]["id"],
        catalog["restaurant"]["id"],
        veg_type=veg_type,
        jain_friendly=False,
    )

    result = db_connection.execute(
        select(Dish.veg_type).where(Dish.id == dish["id"])
    ).scalar_one()

    assert result == veg_type


@pytest.mark.parametrize(
    "allergen_id",
    ["Invalid", "tree-nut", "123allergen", "has space"],
)
def test_invalid_allergen_id(db_connection, allergen_id):
    assert_rejected(
        db_connection,
        lambda: create_allergen(
            db_connection,
            allergen_id,
        ),
        "23514",
    )


def test_duplicate_allergen_mapping(db_connection, catalog):
    assert_rejected(
        db_connection,
        lambda: create_mapping(
            db_connection,
            catalog["dish"]["id"],
            catalog["allergen"],
        ),
        "23505",
    )


def test_mapping_requires_allergen(db_connection, catalog):
    assert_rejected(
        db_connection,
        lambda: create_mapping(
            db_connection,
            catalog["dish"]["id"],
            f"missing_{uuid4().hex}",
        ),
        "23503",
    )


def test_mapping_requires_dish(db_connection, catalog):
    assert_rejected(
        db_connection,
        lambda: create_mapping(
            db_connection,
            f"MISSING-{uuid4().hex}",
            catalog["allergen"],
        ),
        "23503",
    )


def test_referenced_allergen_cannot_be_deleted(
    db_connection,
    catalog,
):
    assert_rejected(
        db_connection,
        lambda: db_connection.execute(
            delete(Allergen).where(Allergen.id == catalog["allergen"])
        ),
        "23001",
    )


def test_referenced_restaurant_cannot_be_deleted(
    db_connection,
    catalog,
):
    assert_rejected(
        db_connection,
        lambda: db_connection.execute(
            delete(Restaurant).where(Restaurant.id == catalog["restaurant"]["id"])
        ),
        "23001",
    )


def test_referenced_batch_cannot_be_deleted(
    db_connection,
    catalog,
):
    assert_rejected(
        db_connection,
        lambda: db_connection.execute(
            delete(IngestionBatch).where(IngestionBatch.id == catalog["batch"]["id"])
        ),
        "23001",
    )


def test_dish_deletion_cascades_mapping(
    db_connection,
    catalog,
):
    dish_id = catalog["dish"]["id"]

    db_connection.execute(delete(Dish).where(Dish.id == dish_id))

    mapping_count = db_connection.execute(
        select(func.count())
        .select_from(DishAllergen)
        .where(DishAllergen.dish_id == dish_id)
    ).scalar_one()

    assert mapping_count == 0

    allergen = db_connection.execute(
        select(Allergen.id).where(Allergen.id == catalog["allergen"])
    ).scalar_one()

    assert allergen == catalog["allergen"]


def test_transaction_rollback(integration_engine):
    with integration_engine.connect() as connection:
        transaction = connection.begin()

        try:
            batch = create_batch(connection)

            restaurant = create_restaurant(
                connection,
                batch["id"],
            )

            dish = create_dish(
                connection,
                batch["id"],
                restaurant["id"],
            )

            allergen = create_allergen(connection)

            create_mapping(
                connection,
                dish["id"],
                allergen,
            )

        finally:
            transaction.rollback()

    with integration_engine.connect() as connection:
        records = [
            (IngestionBatch, batch["id"]),
            (Restaurant, restaurant["id"]),
            (Dish, dish["id"]),
            (Allergen, allergen),
        ]

        for model, record_id in records:
            count = connection.execute(
                select(func.count()).select_from(model).where(model.id == record_id)
            ).scalar_one()

            assert count == 0

        mapping_count = connection.execute(
            select(func.count())
            .select_from(DishAllergen)
            .where(DishAllergen.dish_id == dish["id"])
        ).scalar_one()

        assert mapping_count == 0
