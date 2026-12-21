"""Tests for dataset schema, integrity, and flat-file consistency checks."""

import pytest

from backend.app.datasets.analysis import analyze_records
from backend.app.datasets.validation import (
    DatasetReadError,
    compare_csv_json,
    inspect_record_schema,
    load_json,
    validate_datasets,
)
from backend.tests.dataset_fixtures import DISH, INTENT, RESTAURANT, write_bundle


def test_invalid_json_is_rejected_with_file_context(tmp_path) -> None:
    source = tmp_path / "broken.json"
    source.write_text("{nope", encoding="utf-8")

    with pytest.raises(DatasetReadError, match="broken.json"):
        load_json(source)


def test_nonstandard_json_nan_is_rejected(tmp_path) -> None:
    source = tmp_path / "nonstandard.json"
    source.write_text('[{"rating": NaN}]', encoding="utf-8")

    with pytest.raises(DatasetReadError, match="Non-standard JSON numeric constant"):
        load_json(source)


def test_non_object_json_rows_are_reported_without_aborting_comparison(
    tmp_path,
) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    bundle.files["restaurants.json"].write_text("[null]", encoding="utf-8")

    _, _, report, issues = validate_datasets(bundle)

    comparison = report["schemas"]["restaurants"]["csv_json_consistency"]
    assert comparison["invalid_json_record_count"] == 1
    assert not comparison["consistent"]
    assert any(issue["code"] == "record_not_object" for issue in issues)


def test_boolean_is_not_accepted_as_integer_intent_id() -> None:
    schema, issues = inspect_record_schema("intents", [{**INTENT, "id": True}])

    assert schema["record_count"] == 1
    assert any(
        issue["code"] == "invalid_field_type" and issue["field"] == "id"
        for issue in issues
    )


def test_duplicate_ids_and_orphan_dish_are_critical() -> None:
    restaurants = [RESTAURANT.copy()]
    dishes = [
        DISH.copy(),
        {**DISH, "restaurant_id": "R404", "id": "D0002"},
    ]
    report, issues = analyze_records(restaurants, dishes, [INTENT.copy()])

    assert report["dishes"]["orphan_ids"] == ["D0002"]
    assert {issue["code"] for issue in issues} >= {"orphan_dish_restaurant"}

    _, duplicate_issues = analyze_records(
        restaurants, [DISH.copy(), DISH.copy()], [INTENT.copy()]
    )
    assert any(issue["code"] == "duplicate_identifier" for issue in duplicate_issues)


def test_unhashable_dietary_metadata_is_reported_without_crashing() -> None:
    malformed_dish = {**DISH, "veg_type": ["veg"]}

    report, issues = analyze_records(
        [RESTAURANT.copy()], [malformed_dish], [INTENT.copy()]
    )

    assert report["dishes"]["count"] == 1
    assert any(issue["code"] == "unknown_dietary_category" for issue in issues)


def test_missing_required_fields_and_invalid_types_are_detected() -> None:
    malformed = {key: value for key, value in RESTAURANT.items() if key != "city"}
    malformed["lat"] = "12.9"

    schema, issues = inspect_record_schema("restaurants", [malformed])

    assert "city" not in schema["field_names"]
    assert any(
        issue["code"] == "missing_required_field" and issue["field"] == "city"
        for issue in issues
    )
    assert any(
        issue["code"] == "invalid_field_type" and issue["field"] == "lat"
        for issue in issues
    )
    intent_schema, _ = inspect_record_schema("intents", [INTENT.copy()])
    assert intent_schema["field_inventory"]["profile.budget"]["missing"] == 1


def test_csv_json_consistency_normalizes_types_and_empty_allergen_arrays(
    tmp_path,
) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    records, _, reports, issues = validate_datasets(bundle)

    assert reports["schemas"]["restaurants"]["csv_json_consistency"]["consistent"]
    assert reports["schemas"]["dishes"]["csv_json_consistency"]["consistent"]
    assert records["dishes"][0]["allergens"] == []
    assert not any(issue["code"] == "csv_json_mismatch" for issue in issues)


def test_genuine_csv_json_field_mismatch_is_reported_by_id(tmp_path) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    csv_path = bundle.files["dishes.csv"]
    csv_path.write_text(
        "id,restaurant_id,name,veg_type,jain_friendly,spice_level,allergens,price,prep_minutes,rating\n"
        "D0001,R001,Changed name,veg,True,2,,120,15,4.0\n",
        encoding="utf-8",
    )
    comparison = compare_csv_json(
        "dishes",
        [DISH.copy()],
        [
            {
                "id": "D0001",
                "restaurant_id": "R001",
                "name": "Changed name",
                "veg_type": "veg",
                "jain_friendly": "True",
                "spice_level": "2",
                "allergens": "",
                "price": "120",
                "prep_minutes": "15",
                "rating": "4.0",
            }
        ],
    )

    assert not comparison["consistent"]
    assert comparison["mismatches"] == [{"id": "D0001", "field": "name"}]


def test_duplicate_ids_make_csv_json_comparison_inconsistent() -> None:
    comparison = compare_csv_json(
        "dishes",
        [DISH.copy(), DISH.copy()],
        [
            {"id": "D0001", "restaurant_id": "R001"},
        ],
    )

    assert not comparison["consistent"]
    assert comparison["duplicate_json_ids"] == ["D0001"]


def test_missing_and_explicit_empty_allergen_metadata_remain_distinct(tmp_path) -> None:
    dishes = [
        DISH.copy(),
        {key: value for key, value in DISH.items() if key != "allergens"},
        {**DISH, "id": "D0003", "allergens": None},
    ]
    report, _ = analyze_records([RESTAURANT.copy()], dishes, [INTENT.copy()])

    assert report["dishes"]["allergen_metadata"]["explicit_empty_list_count"] == 1
    assert report["dishes"]["allergen_metadata"]["missing_count"] == 1
    assert report["dishes"]["allergen_metadata"]["null_count"] == 1


def test_csv_empty_required_value_is_critical(tmp_path) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    bundle.files["restaurants.csv"].write_text(
        "id,name,city,cuisine,description,lat,lng,rating,open_hours,is_open,price_band\n"
        "R001,Test Kitchen,,South Indian,Fresh,12.9,77.6,4.2,10:00-22:00,True,2\n",
        encoding="utf-8",
    )

    _, _, _, issues = validate_datasets(bundle)

    assert any(
        issue["code"] == "csv_empty_required_value" and issue["field"] == "city"
        for issue in issues
    )
