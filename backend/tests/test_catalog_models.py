"""Tests for catalog database schema and PostgreSQL compatibility."""

import pytest
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Numeric,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.schema import CreateIndex, CreateTable

from backend.app.db.base import Base
from backend.app.models import (
    Allergen,
    Dish,
    DishAllergen,
    IngestionBatch,
    Restaurant,
)

CATALOG_MODELS = [
    IngestionBatch,
    Restaurant,
    Dish,
    Allergen,
    DishAllergen,
]

EXPECTED_TABLES = {
    "ingestion_batches",
    "restaurants",
    "dishes",
    "allergens",
    "dish_allergens",
}


def get_check_names(model):
    return {
        constraint.name
        for constraint in model.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }


def get_foreign_key(model, column_name):
    column = model.__table__.columns[column_name]
    return next(iter(column.foreign_keys))


def get_index_columns(model):
    return {tuple(index.columns.keys()) for index in model.__table__.indexes}


def test_catalog_tables_registered():
    assert EXPECTED_TABLES.issubset(Base.metadata.tables)


def test_catalog_dependency_order():
    names = [table.name for table in Base.metadata.sorted_tables]

    assert names.index("ingestion_batches") < names.index("restaurants")
    assert names.index("ingestion_batches") < names.index("dishes")
    assert names.index("restaurants") < names.index("dishes")
    assert names.index("dishes") < names.index("dish_allergens")
    assert names.index("allergens") < names.index("dish_allergens")


@pytest.mark.parametrize("model", CATALOG_MODELS)
def test_postgresql_table_compilation(model):
    sql = str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))

    assert f"CREATE TABLE {model.__tablename__}" in sql
    assert "PRIMARY KEY" in sql


@pytest.mark.parametrize("model", CATALOG_MODELS)
def test_postgresql_index_compilation(model):
    for index in model.__table__.indexes:
        sql = str(CreateIndex(index).compile(dialect=postgresql.dialect()))

        assert "CREATE INDEX" in sql
        assert index.name in sql


@pytest.mark.parametrize("model", [Restaurant, Dish])
def test_official_source_ids_preserved(model):
    column = model.__table__.columns["id"]

    assert isinstance(column.type, Text)
    assert column.primary_key
    assert column.nullable is False


def test_ingestion_batch_manifest_type():
    column = IngestionBatch.__table__.columns["manifest"]

    assert isinstance(column.type, JSONB)
    assert column.nullable is False


def test_ingestion_batch_idempotency_constraint():
    constraints = [
        constraint
        for constraint in IngestionBatch.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    ]

    assert any(
        tuple(constraint.columns.keys())
        == ("source_name", "source_version", "manifest_hash")
        for constraint in constraints
    )


def test_ingestion_batch_check_constraints():
    assert {
        "ck_ingestion_batches_valid_status",
        "ck_ingestion_batches_restaurant_count_nonnegative",
        "ck_ingestion_batches_dish_count_nonnegative",
        "ck_ingestion_batches_intent_count_nonnegative",
        "ck_ingestion_batches_valid_manifest_hash",
        "ck_ingestion_batches_valid_completion_time",
        "ck_ingestion_batches_valid_status_completion",
    }.issubset(get_check_names(IngestionBatch))


def test_ingestion_batch_timezone_aware_timestamps():
    for name in ["started_at", "completed_at"]:
        column = IngestionBatch.__table__.columns[name]

        assert isinstance(column.type, DateTime)
        assert column.type.timezone is True


def test_restaurant_batch_foreign_key():
    foreign_key = get_foreign_key(Restaurant, "source_batch_id")

    assert foreign_key.target_fullname == "ingestion_batches.id"
    assert foreign_key.ondelete == "RESTRICT"


def test_restaurant_check_constraints():
    assert {
        "ck_restaurants_valid_latitude",
        "ck_restaurants_valid_longitude",
        "ck_restaurants_valid_price_band",
    }.issubset(get_check_names(Restaurant))


def test_restaurant_search_indexes():
    assert {
        ("city", "cuisine"),
        ("is_open", "city"),
        ("rating",),
        ("source_batch_id",),
    }.issubset(get_index_columns(Restaurant))


def test_restaurant_rating_numeric():
    assert isinstance(
        Restaurant.__table__.columns["rating"].type,
        Numeric,
    )


def test_restaurant_availability_required():
    columns = Restaurant.__table__.columns

    assert columns["is_open"].nullable is False
    assert columns["open_hours"].nullable is False


def test_dish_restaurant_foreign_key():
    foreign_key = get_foreign_key(Dish, "restaurant_id")

    assert foreign_key.target_fullname == "restaurants.id"
    assert foreign_key.ondelete == "RESTRICT"


def test_dish_batch_foreign_key():
    foreign_key = get_foreign_key(Dish, "source_batch_id")

    assert foreign_key.target_fullname == "ingestion_batches.id"
    assert foreign_key.ondelete == "RESTRICT"


def test_dish_price_stored_as_integer_paise():
    column = Dish.__table__.columns["price_paise"]

    assert isinstance(column.type, BigInteger)
    assert column.nullable is False


def test_dish_check_constraints():
    assert {
        "ck_dishes_valid_veg_type",
        "ck_dishes_valid_spice_level",
        "ck_dishes_positive_price",
        "ck_dishes_positive_prep_minutes",
        "ck_dishes_valid_allergen_metadata_status",
    }.issubset(get_check_names(Dish))


def test_dish_spice_range_preserves_zero():
    constraint = next(
        constraint
        for constraint in Dish.__table__.constraints
        if constraint.name == "ck_dishes_valid_spice_level"
    )

    assert str(constraint.sqltext) == ("spice_level BETWEEN 0 AND 5")


def test_dish_allergen_metadata_explicitly_required():
    column = Dish.__table__.columns["allergen_metadata_status"]

    assert column.nullable is False
    assert column.default is None
    assert column.server_default is None


def test_dish_search_indexes():
    assert {
        ("restaurant_id", "price_paise"),
        ("veg_type", "spice_level"),
        ("source_batch_id",),
    }.issubset(get_index_columns(Dish))


def test_allergen_canonical_text_primary_key():
    column = Allergen.__table__.columns["id"]

    assert isinstance(column.type, Text)
    assert column.primary_key


def test_allergen_canonical_identifier_constraint():
    assert "ck_allergens_valid_canonical_id" in get_check_names(Allergen)


def test_dish_allergen_composite_primary_key():
    assert list(DishAllergen.__table__.primary_key.columns.keys()) == [
        "dish_id",
        "allergen_id",
    ]


def test_dish_allergen_dish_foreign_key():
    foreign_key = get_foreign_key(DishAllergen, "dish_id")

    assert foreign_key.target_fullname == "dishes.id"
    assert foreign_key.ondelete == "CASCADE"


def test_dish_allergen_allergen_foreign_key():
    foreign_key = get_foreign_key(DishAllergen, "allergen_id")

    assert foreign_key.target_fullname == "allergens.id"
    assert foreign_key.ondelete == "RESTRICT"


def test_dish_allergen_reverse_lookup_index():
    assert (
        "allergen_id",
        "dish_id",
    ) in get_index_columns(DishAllergen)
