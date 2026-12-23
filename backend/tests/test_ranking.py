"""Tests for Genie SmartRank recommendation scoring."""

from decimal import Decimal

import pytest

from backend.app.schemas.catalog import (
    DeliveryEstimate,
    DishSummary,
    RestaurantAvailability,
    RestaurantSummary,
)
from backend.app.services.ranking import (
    RANKING_WEIGHTS,
    RankingMode,
    RankingWeights,
    calculate_ranking,
    normalize_eta,
    normalize_price,
    normalize_rating,
    rank_dish,
    rank_restaurant,
    resolve_ranking_mode,
    select_ranking_mode,
)


@pytest.mark.parametrize(
    "mode",
    list(RankingMode),
)
def test_all_weights_sum_to_one(mode):
    weights = RANKING_WEIGHTS[mode]

    assert (weights.quality + weights.affordability + weights.speed) == Decimal("1")


@pytest.mark.parametrize(
    "weights",
    [
        ("0.5", "0.5", "0.5"),
        ("-0.1", "0.6", "0.5"),
        ("1.1", "0", "-0.1"),
        ("NaN", "0.5", "0.5"),
        ("Infinity", "0", "0"),
        ("0", "0", "0"),
    ],
)
def test_invalid_weights(weights):
    with pytest.raises(ValueError):
        RankingWeights(*(Decimal(value) for value in weights))


@pytest.mark.parametrize(
    "mode",
    list(RankingMode),
)
def test_mode_resolution(mode):
    assert resolve_ranking_mode(mode.value) == mode


@pytest.mark.parametrize(
    "mode",
    ["unknown", "", None, 123],
)
def test_invalid_modes(mode):
    with pytest.raises(ValueError):
        resolve_ranking_mode(mode)


@pytest.mark.parametrize(
    ("price", "eta", "expected"),
    [
        (None, None, RankingMode.BALANCED),
        (20000, None, RankingMode.BUDGET),
        (15000, 45, RankingMode.BUDGET),
        (20001, None, RankingMode.BALANCED),
        (None, 30, RankingMode.EXPRESS),
        (None, 31, RankingMode.BALANCED),
        (15000, 25, RankingMode.BALANCED),
        (30000, 20, RankingMode.EXPRESS),
        (30000, 45, RankingMode.BALANCED),
    ],
)
def test_adaptive_mode_selection(
    price,
    eta,
    expected,
):
    assert (
        select_ranking_mode(
            max_price_paise=price,
            max_eta_minutes=eta,
        )
        == expected
    )


def test_explicit_mode_takes_priority():
    assert (
        select_ranking_mode(
            requested_mode="quality",
            max_price_paise=10000,
            max_eta_minutes=20,
        )
        == RankingMode.QUALITY
    )


@pytest.mark.parametrize(
    "price",
    [-1, True, "20000", 10.5],
)
def test_invalid_price_constraint(price):
    with pytest.raises(ValueError):
        select_ranking_mode(max_price_paise=price)


@pytest.mark.parametrize(
    "eta",
    [0, -1, True, "30", 10.5],
)
def test_invalid_eta_constraint(eta):
    with pytest.raises(ValueError):
        select_ranking_mode(max_eta_minutes=eta)


@pytest.mark.parametrize(
    ("rating", "expected"),
    [
        ("0", "0"),
        ("2.5", "0.5"),
        ("4.5", "0.9"),
        ("5", "1"),
    ],
)
def test_rating_normalization(
    rating,
    expected,
):
    assert normalize_rating(Decimal(rating)) == Decimal(expected)


@pytest.mark.parametrize(
    "rating",
    [
        Decimal("-1"),
        Decimal("5.1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        "4.5",
        True,
    ],
)
def test_invalid_rating(rating):
    with pytest.raises(ValueError):
        normalize_rating(rating)


@pytest.mark.parametrize(
    ("price", "expected"),
    [
        (None, "0"),
        (10000, "0.5"),
        (30000, "0.25"),
    ],
)
def test_price_normalization(
    price,
    expected,
):
    assert normalize_price(price) == Decimal(expected)


@pytest.mark.parametrize(
    "price",
    [0, -1, True, "10000", 100.5],
)
def test_invalid_price(price):
    with pytest.raises(ValueError):
        normalize_price(price)


@pytest.mark.parametrize(
    ("eta", "expected"),
    [
        (None, "0"),
        (30, "0.5"),
        (90, "0.25"),
    ],
)
def test_eta_normalization(
    eta,
    expected,
):
    assert normalize_eta(eta) == Decimal(expected)


@pytest.mark.parametrize(
    "eta",
    [0, -1, True, "30", 15.5],
)
def test_invalid_eta(eta):
    with pytest.raises(ValueError):
        normalize_eta(eta)


def score(
    *,
    rating="4.5",
    price=15000,
    eta=25,
    mode=RankingMode.BALANCED,
):
    return calculate_ranking(
        rating=Decimal(rating),
        price_paise=price,
        eta_minutes=eta,
        mode=mode,
    )


@pytest.mark.parametrize(
    "mode",
    list(RankingMode),
)
def test_score_bounds(mode):
    result = score(mode=mode)

    assert Decimal("0") <= result.total_score <= Decimal("1")

    assert Decimal("0") <= result.score_out_of_100 <= Decimal("100")


def test_legacy_formula_compatibility():
    result = score(
        rating="4.5",
        price=10000,
        eta=30,
        mode="legacy",
    )

    expected = (
        Decimal("0.9") * Decimal("0.50")
        + Decimal("0.5") * Decimal("0.25")
        + Decimal("0.5") * Decimal("0.25")
    )

    assert result.total_score == expected
    assert result.score_out_of_100 == Decimal("70.00")


def test_weighted_score_consistency():
    result = score()

    expected = (
        result.quality_score * result.weights.quality
        + result.affordability_score * result.weights.affordability
        + result.speed_score * result.weights.speed
    )

    assert result.total_score == expected


def test_deterministic_result():
    assert score() == score()


def test_higher_rating_improves_score():
    assert score(rating="4.8").total_score > score(rating="3.5").total_score


def test_lower_price_improves_score():
    assert score(price=10000).total_score > score(price=30000).total_score


def test_faster_delivery_improves_score():
    assert score(eta=15).total_score > score(eta=60).total_score


def test_budget_mode_prefers_affordability():
    cheap = score(
        rating="3.5",
        price=10000,
        eta=30,
        mode="budget",
    )

    expensive = score(
        rating="5",
        price=40000,
        eta=30,
        mode="budget",
    )

    assert cheap.total_score > expensive.total_score


def test_express_mode_prefers_speed():
    fast = score(
        rating="3.5",
        price=20000,
        eta=15,
        mode="express",
    )

    slow = score(
        rating="5",
        price=20000,
        eta=60,
        mode="express",
    )

    assert fast.total_score > slow.total_score


def test_quality_mode_prefers_rating():
    high_quality = score(
        rating="5",
        price=30000,
        eta=30,
        mode="quality",
    )

    low_quality = score(
        rating="3",
        price=10000,
        eta=30,
        mode="quality",
    )

    assert high_quality.total_score > low_quality.total_score


def test_missing_metadata_not_rewarded():
    complete = score()

    incomplete = score(
        price=None,
        eta=None,
    )

    assert incomplete.total_score < complete.total_score

    assert incomplete.affordability_score == 0
    assert incomplete.speed_score == 0


def test_explanations_are_factual():
    result = score(
        rating="4.5",
        price=15000,
        eta=25,
    )

    assert "Catalog rating: 4.5/5." in result.reasons

    assert "Dish price: INR 150.00." in result.reasons

    assert "Estimated delivery: 25 minutes." in result.reasons

    assert "Ranking strategy: balanced." in result.reasons


def test_missing_metadata_explanation():
    result = score(
        price=None,
        eta=None,
    )

    assert "Price information unavailable." in result.reasons

    assert "Delivery estimate unavailable." in result.reasons


def delivery_estimate():
    return DeliveryEstimate(
        distance_km=2.0,
        travel_minutes=10,
        prep_minutes=15,
        eta_minutes=25,
        location_source="city_center",
    )


def restaurant(**changes):
    payload = {
        "id": "R001",
        "name": "Test Restaurant",
        "city": "Bengaluru",
        "cuisine": "South Indian",
        "rating": Decimal("4.5"),
        "price_band": 2,
        "open_hours": "10:00-23:00",
        "availability": RestaurantAvailability(
            is_open=True,
            reason="open",
        ),
        "matching_dish_count": 5,
        "min_matching_price_paise": 15000,
        "delivery_estimate": delivery_estimate(),
    }

    payload.update(changes)

    return RestaurantSummary(**payload)


def dish(**changes):
    payload = {
        "id": "D0001",
        "restaurant_id": "R001",
        "name": "Test Dish",
        "veg_type": "veg",
        "jain_friendly": False,
        "spice_level": 3,
        "price_paise": 15000,
        "prep_minutes": 15,
        "rating": Decimal("4.5"),
        "allergens": [],
        "allergen_metadata_status": "known",
        "delivery_estimate": delivery_estimate(),
    }

    payload.update(changes)

    return DishSummary(**payload)


@pytest.mark.parametrize(
    "mode",
    list(RankingMode),
)
def test_restaurant_ranking_adapter(mode):
    result = rank_restaurant(
        restaurant(),
        mode=mode,
    )

    assert result.total_score == score(mode=mode).total_score


@pytest.mark.parametrize(
    "mode",
    list(RankingMode),
)
def test_dish_ranking_adapter(mode):
    result = rank_dish(
        dish(),
        mode=mode,
    )

    assert result.total_score == score(mode=mode).total_score


def test_restaurant_minimum_price_explanation():
    result = rank_restaurant(restaurant())

    assert "Matching dishes start at INR 150.00." in result.reasons


def test_restaurant_missing_estimate():
    result = rank_restaurant(restaurant(delivery_estimate=None))

    assert result.speed_score == 0


def test_restaurant_missing_price():
    result = rank_restaurant(restaurant(min_matching_price_paise=None))

    assert result.affordability_score == 0


def test_dish_preparation_fallback():
    result = rank_dish(dish(delivery_estimate=None))

    assert result.speed_score == normalize_eta(15)

    assert "Preparation time: 15 minutes." in result.reasons

    assert not any("Estimated delivery" in reason for reason in result.reasons)


def test_ranking_version_available():
    assert score().version == "1.0.0"


def test_ranking_does_not_mutate_dish():
    item = dish()

    before = item.model_dump()

    rank_dish(
        item,
        mode="budget",
    )

    assert item.model_dump() == before


def test_ranking_does_not_mutate_restaurant():
    item = restaurant()

    before = item.model_dump()

    rank_restaurant(
        item,
        mode="express",
    )

    assert item.model_dump() == before
