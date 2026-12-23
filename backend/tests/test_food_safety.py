"""Tests for Genie Guardian food safety rules."""

import pytest

from backend.app.guardrails.food_safety import (
    FoodSafetyError,
    SafetyPreferences,
    enforce_food_filters,
    evaluate_food_safety,
    is_diet_compatible,
    merge_preferences,
    normalize_allergens,
    normalize_diet,
)
from backend.app.schemas.catalog import (
    MenuQuery,
    RestaurantSearchQuery,
)


@pytest.mark.parametrize(
    ("diet", "expected"),
    [
        (" VEG ", "veg"),
        ("JAIN", "jain"),
        ("EGGETARIAN", "eggetarian"),
        ("Nonveg", "nonveg"),
        (None, None),
    ],
)
def test_diet_normalization(diet, expected):
    assert normalize_diet(diet) == expected


@pytest.mark.parametrize(
    "diet",
    ["vegan", "invalid", "", 123, True],
)
def test_invalid_diet(diet):
    with pytest.raises(FoodSafetyError):
        normalize_diet(diet)


def test_allergen_normalization():
    result = normalize_allergens([" Peanut ", "GLUTEN", "peanut"])

    assert result == frozenset({"peanut", "gluten"})


@pytest.mark.parametrize(
    "allergens",
    [
        None,
        "peanut",
        b"peanut",
        123,
        ["unknown"],
        [None],
        [123],
        [""],
    ],
)
def test_invalid_allergens(allergens):
    with pytest.raises(FoodSafetyError):
        normalize_allergens(allergens)


@pytest.mark.parametrize(
    ("diet", "expected"),
    [
        (None, [True, True, True, True]),
        ("nonveg", [True, True, True, True]),
        ("eggetarian", [True, True, True, False]),
        ("veg", [True, True, False, False]),
        ("jain", [False, True, False, False]),
    ],
)
@pytest.mark.parametrize(
    ("veg_type", "jain_friendly", "index"),
    [
        ("veg", False, 0),
        ("veg", True, 1),
        ("egg", False, 2),
        ("nonveg", False, 3),
    ],
)
def test_diet_compatibility_matrix(
    diet,
    expected,
    veg_type,
    jain_friendly,
    index,
):
    assert (
        is_diet_compatible(
            diet=diet,
            veg_type=veg_type,
            jain_friendly=jain_friendly,
        )
        is expected[index]
    )


@pytest.mark.parametrize(
    "veg_type",
    ["egg", "nonveg"],
)
def test_jain_flag_cannot_override_diet(
    veg_type,
):
    assert not is_diet_compatible(
        diet="jain",
        veg_type=veg_type,
        jain_friendly=True,
    )


@pytest.mark.parametrize(
    ("stored", "requested", "expected"),
    [
        ("veg", "nonveg", "veg"),
        ("veg", "eggetarian", "veg"),
        ("veg", "jain", "jain"),
        ("jain", "veg", "jain"),
        ("jain", "nonveg", "jain"),
        ("eggetarian", "veg", "veg"),
        ("eggetarian", "nonveg", "eggetarian"),
        ("nonveg", "veg", "veg"),
        ("nonveg", "jain", "jain"),
        ("veg", None, "veg"),
        (None, "veg", "veg"),
        (None, None, None),
    ],
)
def test_merge_diet_restrictions(
    stored,
    requested,
    expected,
):
    result = merge_preferences(
        SafetyPreferences(diet=stored),
        SafetyPreferences(diet=requested),
    )

    assert result.diet == expected


def test_allergen_union():
    stored = SafetyPreferences(allergens=frozenset({"peanut", "dairy"}))

    requested = SafetyPreferences(allergens=frozenset({"gluten", "peanut"}))

    result = merge_preferences(
        stored,
        requested,
    )

    assert result.allergens == frozenset({"peanut", "dairy", "gluten"})


def test_empty_request_cannot_remove_allergens():
    result = merge_preferences(
        SafetyPreferences(allergens=frozenset({"peanut"})),
        SafetyPreferences(),
    )

    assert result.allergens == frozenset({"peanut"})


@pytest.mark.parametrize(
    "query_type",
    [
        RestaurantSearchQuery,
        MenuQuery,
    ],
)
def test_effective_query_preserves_restrictions(
    query_type,
):
    original = query_type(
        diet="nonveg",
        exclude_allergens=["gluten"],
        max_price_paise=30000,
        max_eta_minutes=30,
        limit=5,
    )

    stored = SafetyPreferences(
        diet="veg",
        allergens=frozenset({"peanut"}),
    )

    result = enforce_food_filters(
        original,
        stored=stored,
    )

    assert type(result) is query_type
    assert result.diet == "veg"
    assert result.exclude_allergens == [
        "gluten",
        "peanut",
    ]
    assert result.max_price_paise == 30000
    assert result.max_eta_minutes == 30
    assert result.limit == 5

    # The original request remains unchanged.
    assert original.diet == "nonveg"
    assert original.exclude_allergens == ["gluten"]


def evaluate(
    *,
    diet="veg",
    restricted=(),
    veg_type="veg",
    jain_friendly=False,
    declared=(),
    status="known",
):
    return evaluate_food_safety(
        preferences=SafetyPreferences(
            diet=diet,
            allergens=frozenset(restricted),
        ),
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        allergens=declared,
        allergen_metadata_status=status,
    )


def test_compatible_dish_allowed():
    decision = evaluate(
        restricted=("peanut",),
        declared=("gluten",),
    )

    assert decision.allowed
    assert decision.codes == ()


def test_nonvegetarian_dish_rejected():
    decision = evaluate(veg_type="nonveg")

    assert not decision.allowed
    assert decision.codes == ("DIET_VIOLATION",)


@pytest.mark.parametrize(
    "allergen",
    [
        "dairy",
        "gluten",
        "soy",
        "peanut",
        "tree_nut",
        "egg",
        "shellfish",
    ],
)
def test_each_allergen_rejected(allergen):
    decision = evaluate(
        restricted=(allergen,),
        declared=(allergen,),
    )

    assert not decision.allowed

    assert decision.codes == ("ALLERGEN_VIOLATION",)

    assert decision.violations[0].allergens == (allergen,)


def test_multiple_allergen_conflicts():
    decision = evaluate(
        restricted=("peanut", "dairy"),
        declared=("peanut", "dairy", "soy"),
    )

    assert not decision.allowed

    assert decision.violations[0].allergens == (
        "dairy",
        "peanut",
    )


def test_multiple_safety_violations():
    decision = evaluate(
        diet="veg",
        veg_type="nonveg",
        restricted=("shellfish",),
        declared=("shellfish",),
    )

    assert not decision.allowed

    assert decision.codes == (
        "DIET_VIOLATION",
        "ALLERGEN_VIOLATION",
    )


def test_unknown_metadata_with_allergy():
    decision = evaluate(
        restricted=("peanut",),
        status="unknown",
    )

    assert not decision.allowed

    assert decision.codes == ("UNKNOWN_ALLERGEN_METADATA",)


def test_unknown_metadata_without_restrictions():
    decision = evaluate(status="unknown")

    assert decision.allowed


def test_unknown_metadata_with_declared_conflict():
    decision = evaluate(
        restricted=("peanut",),
        declared=("peanut",),
        status="unknown",
    )

    assert not decision.allowed

    assert decision.codes == (
        "UNKNOWN_ALLERGEN_METADATA",
        "ALLERGEN_VIOLATION",
    )


@pytest.mark.parametrize(
    "status",
    ["", None, "invalid"],
)
def test_invalid_metadata_status(status):
    decision = evaluate(status=status)

    assert not decision.allowed

    assert "INVALID_ALLERGEN_METADATA" in (decision.codes)


@pytest.mark.parametrize(
    "veg_type",
    ["unknown", "", None, 123],
)
def test_invalid_diet_metadata(veg_type):
    decision = evaluate(veg_type=veg_type)

    assert not decision.allowed

    assert "INVALID_DIET_METADATA" in (decision.codes)


@pytest.mark.parametrize(
    "jain_friendly",
    [None, "true", 1, 0],
)
def test_invalid_jain_metadata(
    jain_friendly,
):
    decision = evaluate(jain_friendly=jain_friendly)

    assert not decision.allowed

    assert "INVALID_DIET_METADATA" in (decision.codes)


@pytest.mark.parametrize(
    "declared",
    [
        None,
        "peanut",
        ["unsupported"],
        [123],
    ],
)
def test_invalid_declared_allergen_data(
    declared,
):
    decision = evaluate(declared=declared)

    assert not decision.allowed

    assert "INVALID_ALLERGEN_DATA" in (decision.codes)


def test_empty_known_allergens():
    decision = evaluate(
        restricted=("peanut",),
        declared=(),
        status="known",
    )

    assert decision.allowed


def test_real_demo_dish_compatible():
    decision = evaluate(
        diet="veg",
        restricted=("peanut",),
        veg_type="veg",
        jain_friendly=False,
        declared=("gluten",),
        status="known",
    )

    assert decision.allowed


def test_real_demo_dish_gluten_rejection():
    decision = evaluate(
        restricted=("gluten",),
        declared=("gluten",),
    )

    assert not decision.allowed

    assert decision.codes == ("ALLERGEN_VIOLATION",)
