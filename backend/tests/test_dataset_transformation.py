"""Unit tests for database-independent dataset transformations."""

from copy import deepcopy
from decimal import Decimal

import pytest

from backend.app.datasets.discovery import REQUIRED_FILES
from backend.app.datasets.transformation import (
    KNOWN_ALLERGENS,
    MAX_BIGINT,
    DatasetTransformationError,
    build_manifest,
    normalize_allergens,
    rupees_to_paise,
    transform_catalog,
    transform_dish,
    transform_restaurant,
)


@pytest.fixture
def restaurant():
    return {
        "id": "R001",
        "name": "Test Restaurant",
        "city": "Bengaluru",
        "cuisine": "South Indian",
        "description": "Synthetic restaurant description.",
        "lat": 12.9716,
        "lng": 77.5946,
        "rating": 4.2,
        "open_hours": "10:00-23:00",
        "is_open": True,
        "price_band": 2,
    }


@pytest.fixture
def dish():
    return {
        "id": "D0001",
        "restaurant_id": "R001",
        "name": "Test Dish",
        "veg_type": "veg",
        "jain_friendly": True,
        "spice_level": 0,
        "allergens": ["dairy", "gluten"],
        "price": 149.99,
        "prep_minutes": 15,
        "rating": 4.3,
    }


@pytest.fixture
def records(restaurant, dish):
    return {
        "restaurants": [restaurant],
        "dishes": [dish],
        "intents": [
            {
                "id": 1,
                "profile": {
                    "diet": "veg",
                    "allergens": [],
                    "city": "Bengaluru",
                },
                "text": "Find a vegetarian meal.",
                "expect": {"diet_ok": True},
            }
        ],
    }


@pytest.fixture
def fingerprints():
    return {
        name: {
            "path": name,
            "sha256": "a" * 64,
            "bytes": 100,
        }
        for name in REQUIRED_FILES
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (250, 25000),
        (149.99, 14999),
        (0.01, 1),
        (0.1, 10),
        (0.29, 29),
        (Decimal("19.90"), 1990),
        (Decimal("1.2300"), 123),
        (Decimal("92233720368547758.07"), MAX_BIGINT),
    ],
)
def test_valid_money_conversion(value, expected):
    assert rupees_to_paise(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        0,
        -1,
        -0.01,
        True,
        False,
        None,
        "149.99",
        [],
        {},
        float("nan"),
        float("inf"),
        float("-inf"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("0.001"),
        Decimal("12.345"),
        Decimal("92233720368547758.08"),
    ],
)
def test_invalid_money_is_rejected(value):
    with pytest.raises(DatasetTransformationError):
        rupees_to_paise(value)


def test_all_supported_allergens():
    assert normalize_allergens(list(KNOWN_ALLERGENS)) == tuple(sorted(KNOWN_ALLERGENS))


def test_allergen_normalization():
    assert normalize_allergens([" Dairy ", "gluten", "DAIRY"]) == ("dairy", "gluten")


def test_empty_allergens():
    assert normalize_allergens([]) == ()


@pytest.mark.parametrize(
    "value",
    [
        None,
        "dairy",
        {},
        ["unknown"],
        ["milk"],
        ["dairy", None],
        [123],
        [""],
        [" "],
        ["shellfish", "invalid"],
    ],
)
def test_invalid_allergens(value):
    with pytest.raises(DatasetTransformationError):
        normalize_allergens(value)


def test_restaurant_transformation(restaurant):
    result = transform_restaurant(restaurant)

    assert result["id"] == "R001"
    assert result["latitude"] == 12.9716
    assert result["longitude"] == 77.5946
    assert result["rating"] == Decimal("4.2")
    assert result["description"] == restaurant["description"]
    assert result["is_open"] is True
    assert result["price_band"] == 2

    assert "lat" not in result
    assert "lng" not in result


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", ""),
        ("id", None),
        ("id", "R001\x00"),
        ("name", " "),
        ("city", None),
        ("description", ""),
        ("lat", 91),
        ("lat", -91),
        ("lng", 181),
        ("lng", -181),
        ("lat", float("nan")),
        ("lng", True),
        ("rating", float("inf")),
        ("price_band", 0),
        ("price_band", 5),
        ("price_band", True),
        ("is_open", "true"),
        ("is_open", 1),
    ],
)
def test_invalid_restaurant(restaurant, field, value):
    restaurant[field] = value

    with pytest.raises(DatasetTransformationError):
        transform_restaurant(restaurant)


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [
        (-90, -180),
        (90, 180),
        (0, 0),
    ],
)
def test_valid_coordinate_boundaries(restaurant, latitude, longitude):
    restaurant["lat"] = latitude
    restaurant["lng"] = longitude

    result = transform_restaurant(restaurant)

    assert result["latitude"] == latitude
    assert result["longitude"] == longitude


def test_dish_transformation(dish):
    result, allergens = transform_dish(dish)

    assert result["id"] == "D0001"
    assert result["restaurant_id"] == "R001"
    assert result["price_paise"] == 14999
    assert result["spice_level"] == 0
    assert result["rating"] == Decimal("4.3")
    assert result["allergen_metadata_status"] == "known"
    assert allergens == ("dairy", "gluten")

    assert "price" not in result
    assert "allergens" not in result


@pytest.mark.parametrize("spice_level", range(6))
def test_valid_spice_levels(dish, spice_level):
    dish["spice_level"] = spice_level

    result, _ = transform_dish(dish)

    assert result["spice_level"] == spice_level


@pytest.mark.parametrize(
    "veg_type",
    ["veg", "egg", "nonveg"],
)
def test_valid_dietary_categories(dish, veg_type):
    dish["veg_type"] = veg_type

    result, _ = transform_dish(dish)

    assert result["veg_type"] == veg_type


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", ""),
        ("restaurant_id", None),
        ("name", ""),
        ("veg_type", "vegan"),
        ("veg_type", "jain"),
        ("veg_type", "VEG"),
        ("jain_friendly", 1),
        ("jain_friendly", "true"),
        ("spice_level", -1),
        ("spice_level", 6),
        ("spice_level", True),
        ("price", -10),
        ("price", Decimal("10.001")),
        ("prep_minutes", 0),
        ("prep_minutes", -1),
        ("prep_minutes", 2_147_483_648),
        ("prep_minutes", 1.5),
        ("rating", float("nan")),
        ("allergens", None),
        ("allergens", ["unknown"]),
    ],
)
def test_invalid_dish(dish, field, value):
    dish[field] = value

    with pytest.raises(DatasetTransformationError):
        transform_dish(dish)


def test_missing_allergen_metadata(dish):
    del dish["allergens"]

    with pytest.raises(DatasetTransformationError):
        transform_dish(dish)


def test_known_empty_allergen_metadata(dish):
    dish["allergens"] = []

    result, allergens = transform_dish(dish)

    assert result["allergen_metadata_status"] == "known"
    assert allergens == ()


def test_catalog_counts(records):
    result = transform_catalog(records)

    assert result.counts == {
        "restaurants": 1,
        "dishes": 1,
        "allergens": 2,
        "dish_allergens": 2,
        "intents": 1,
    }


def test_catalog_allergen_relationships(records):
    result = transform_catalog(records)

    assert result.allergens == (
        {"id": "dairy"},
        {"id": "gluten"},
    )

    assert result.dish_allergens == (
        {
            "dish_id": "D0001",
            "allergen_id": "dairy",
        },
        {
            "dish_id": "D0001",
            "allergen_id": "gluten",
        },
    )


def test_duplicate_allergen_relationships_removed(records):
    records["dishes"][0]["allergens"] = [
        "dairy",
        "dairy",
        "gluten",
    ]

    result = transform_catalog(records)

    assert result.counts["dish_allergens"] == 2


def test_duplicate_restaurant_rejected(records):
    records["restaurants"].append(deepcopy(records["restaurants"][0]))

    with pytest.raises(
        DatasetTransformationError,
        match="Duplicate restaurant",
    ):
        transform_catalog(records)


def test_duplicate_dish_rejected(records):
    records["dishes"].append(deepcopy(records["dishes"][0]))

    with pytest.raises(
        DatasetTransformationError,
        match="Duplicate dish",
    ):
        transform_catalog(records)


def test_orphan_dish_rejected(records):
    records["dishes"][0]["restaurant_id"] = "R999"

    with pytest.raises(
        DatasetTransformationError,
        match="unknown restaurant",
    ):
        transform_catalog(records)


@pytest.mark.parametrize(
    "dataset",
    ["restaurants", "dishes"],
)
def test_empty_catalog_rejected(records, dataset):
    records[dataset] = []

    with pytest.raises(DatasetTransformationError):
        transform_catalog(records)


@pytest.mark.parametrize(
    "dataset",
    ["restaurants", "dishes", "intents"],
)
def test_missing_dataset_rejected(records, dataset):
    del records[dataset]

    with pytest.raises(DatasetTransformationError):
        transform_catalog(records)


@pytest.mark.parametrize(
    "dataset",
    ["restaurants", "dishes", "intents"],
)
def test_non_object_record_rejected(records, dataset):
    records[dataset].append("invalid")

    with pytest.raises(DatasetTransformationError):
        transform_catalog(records)


def test_source_data_is_not_modified(records):
    original = deepcopy(records)

    transform_catalog(records)

    assert records == original


def test_source_identifiers_preserved(records):
    records["restaurants"][0]["id"] = "R00001"
    records["dishes"][0]["restaurant_id"] = "R00001"
    records["dishes"][0]["id"] = "D000001"

    result = transform_catalog(records)

    assert result.restaurants[0]["id"] == "R00001"
    assert result.dishes[0]["id"] == "D000001"
    assert result.dishes[0]["restaurant_id"] == "R00001"


def test_catalog_order_is_deterministic(records):
    second = deepcopy(records["dishes"][0])
    second["id"] = "D0002"

    records["dishes"].append(second)

    first_result = transform_catalog(records)

    records["dishes"].reverse()

    second_result = transform_catalog(records)

    assert first_result == second_result


def test_manifest_structure(fingerprints):
    manifest, digest = build_manifest(fingerprints)

    assert manifest["manifest_version"] == 1
    assert manifest["source_name"] == "twiggy_genie"
    assert manifest["source_version"] == "v1"
    assert len(manifest["files"]) == 6
    assert len(digest) == 64
    assert int(digest, 16) >= 0


def test_manifest_is_deterministic(fingerprints):
    reversed_fingerprints = dict(reversed(list(fingerprints.items())))

    assert build_manifest(fingerprints) == build_manifest(reversed_fingerprints)


def test_manifest_ignores_local_paths(fingerprints):
    original = build_manifest(fingerprints)

    for entry in fingerprints.values():
        entry["path"] = "different/local/path"

    assert build_manifest(fingerprints) == original


def test_manifest_changes_when_file_changes(fingerprints):
    _, original = build_manifest(fingerprints)

    fingerprints["dishes.json"]["sha256"] = "b" * 64

    _, changed = build_manifest(fingerprints)

    assert original != changed


def test_manifest_changes_when_size_changes(fingerprints):
    _, original = build_manifest(fingerprints)

    fingerprints["dishes.json"]["bytes"] += 1

    _, changed = build_manifest(fingerprints)

    assert original != changed


def test_manifest_missing_file(fingerprints):
    del fingerprints["dishes.json"]

    with pytest.raises(DatasetTransformationError):
        build_manifest(fingerprints)


def test_manifest_unexpected_file(fingerprints):
    fingerprints["extra.json"] = {
        "sha256": "a" * 64,
        "bytes": 100,
    }

    with pytest.raises(DatasetTransformationError):
        build_manifest(fingerprints)


@pytest.mark.parametrize(
    "digest",
    [
        None,
        "",
        "a" * 63,
        "a" * 65,
        "z" * 64,
        "A" * 64,
        123,
    ],
)
def test_manifest_invalid_hash(fingerprints, digest):
    fingerprints["dishes.json"]["sha256"] = digest

    with pytest.raises(DatasetTransformationError):
        build_manifest(fingerprints)


@pytest.mark.parametrize(
    "size",
    [None, 0, -1, True, 1.5, "100"],
)
def test_manifest_invalid_size(fingerprints, size):
    fingerprints["dishes.json"]["bytes"] = size

    with pytest.raises(DatasetTransformationError):
        build_manifest(fingerprints)


def test_manifest_invalid_entry(fingerprints):
    fingerprints["dishes.json"] = None

    with pytest.raises(DatasetTransformationError):
        build_manifest(fingerprints)
