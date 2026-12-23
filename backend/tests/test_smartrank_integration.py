"""SmartRank integration with discovery, strict filters, and pagination."""

from datetime import datetime
from decimal import Decimal
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from backend.app.guardrails.food_safety import (
    SafetyPreferences,
    enforce_food_filters,
)
from backend.app.schemas.catalog import (
    MenuQuery,
    MenuResponse,
    RestaurantSearchQuery,
    RestaurantSearchResponse,
)
from backend.app.services import menu, restaurant_search
from backend.app.services.catalog_repository import DishRecord, RestaurantRecord
from backend.app.services.geospatial import resolve_delivery_location
from backend.app.services.ranking import (
    RANKING_VERSION,
    RANKING_WEIGHTS,
    RankingMode,
    rank_dish,
    rank_restaurant,
)

NOW = datetime(2026, 12, 23, 19, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


def restaurant(restaurant_id, rating):
    return RestaurantRecord(
        id=restaurant_id,
        name="Test Kitchen",
        city="Bengaluru",
        cuisine="North Indian",
        latitude=12.9716,
        longitude=77.5946,
        rating=Decimal(rating),
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )


def dish(dish_id, restaurant_id, rating, price, prep):
    return DishRecord(
        id=dish_id,
        restaurant_id=restaurant_id,
        name="Test Dish",
        veg_type="veg",
        jain_friendly=False,
        spice_level=2,
        price_paise=price,
        prep_minutes=prep,
        rating=Decimal(rating),
        allergen_metadata_status="known",
        allergens=(),
    )


@pytest.fixture
def discover(monkeypatch):
    """Use real discovery services with controlled repository candidates."""

    def execute(kind, *, only_second=False, **query_values):
        session = Mock()
        location = resolve_delivery_location(city="Bengaluru")
        # Both restaurants share the city center, so ETA = prep + 3.
        restaurants = (
            restaurant("R001", "4.8"),
            restaurant("R002", "4.0"),
        )
        if kind == "restaurant":
            if only_second:
                restaurants = restaurants[1:]
            candidates = (
                dish("D0001", "R001", "4.8", 30000, 37),
                dish("D0002", "R002", "4.0", 12000, 17),
            )
            monkeypatch.setattr(
                restaurant_search,
                "find_restaurant_candidates",
                Mock(return_value=restaurants),
            )
            repository = Mock(
                return_value=candidates[1:] if only_second else candidates
            )
            monkeypatch.setattr(restaurant_search, "find_dish_candidates", repository)
            query = RestaurantSearchQuery(**query_values)
            result = restaurant_search.search_restaurants(
                session,
                query=query,
                customer_location=location,
                now=NOW,
            )
        else:
            candidates = (
                dish("D0001", "R001", "4.8", 30000, 37),
                dish("D0002", "R001", "4.0", 12000, 17),
            )
            monkeypatch.setattr(
                menu, "get_restaurant_record", Mock(return_value=restaurants[0])
            )
            repository = Mock(
                return_value=candidates[1:] if only_second else candidates
            )
            monkeypatch.setattr(menu, "find_dish_candidates", repository)
            query = MenuQuery(**query_values)
            result = menu.get_menu(
                session,
                restaurant_id="R001",
                query=query,
                customer_location=location,
                now=NOW,
            )
        return result, repository

    return execute


def expected_id(kind, winner):
    return f"R{winner:03d}" if kind == "restaurant" else f"D{winner:04d}"


@pytest.mark.parametrize("kind", ["restaurant", "menu"])
@pytest.mark.parametrize(
    ("strategy", "selected", "winner"),
    [
        ("auto", "balanced", 2),
        ("legacy", "legacy", 2),
        ("balanced", "balanced", 2),
        ("budget", "budget", 2),
        ("express", "express", 2),
        ("quality", "quality", 1),
    ],
)
def test_strategy_changes_recommendations(discover, kind, strategy, selected, winner):
    result, _ = discover(kind, ranking_mode=strategy)
    assert result.pagination.total == 2
    assert result.items[0].id == expected_id(kind, winner)

    adapter = rank_restaurant if kind == "restaurant" else rank_dish
    for item in result.items:
        explanation = item.ranking
        expected = adapter(item, mode=selected)

        assert explanation is not None
        assert explanation.mode == selected
        assert explanation.version == RANKING_VERSION
        assert explanation.total_score == expected.total_score
        assert explanation.score_out_of_100 == expected.score_out_of_100
        assert explanation.quality_score == expected.quality_score
        assert explanation.affordability_score == expected.affordability_score
        assert explanation.speed_score == expected.speed_score
        weights = RANKING_WEIGHTS[RankingMode(selected)]
        assert explanation.weights.quality == weights.quality
        assert explanation.weights.affordability == weights.affordability
        assert explanation.weights.speed == weights.speed
        assert explanation.reasons[: len(expected.reasons)] == expected.reasons

    response_type = RestaurantSearchResponse if kind == "restaurant" else MenuResponse
    assert response_type.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("kind", ["restaurant", "menu"])
@pytest.mark.parametrize(
    ("constraints", "selected"),
    [
        ({"max_price_paise": 20000}, "budget"),
        ({"max_price_paise": 20001}, "balanced"),
        ({"max_eta_minutes": 30}, "express"),
        ({"max_eta_minutes": 31}, "balanced"),
        ({"max_price_paise": 20000, "max_eta_minutes": 30}, "balanced"),
        (
            {
                "max_price_paise": 20000,
                "max_eta_minutes": 30,
                "ranking_mode": "quality",
            },
            "quality",
        ),
    ],
)
def test_adaptive_strategy(discover, kind, constraints, selected):
    # Candidate B satisfies every tested constraint.
    result, repository = discover(kind, only_second=True, **constraints)

    assert len(result.items) == 1
    assert result.items[0].ranking.mode == selected

    filters = repository.call_args.kwargs["filters"]
    for field, value in constraints.items():
        assert getattr(filters, field) == value


@pytest.mark.parametrize("kind", ["restaurant", "menu"])
def test_ranking_precedes_pagination(discover, kind):
    first, _ = discover(kind, ranking_mode="quality", limit=1)
    second, _ = discover(kind, ranking_mode="quality", limit=1, offset=1)

    assert first.pagination.total == second.pagination.total == 2
    assert first.pagination.has_more is True
    assert second.pagination.has_more is False
    assert first.items[0].id == expected_id(kind, 1)
    assert second.items[0].id == expected_id(kind, 2)


@pytest.mark.parametrize(
    ("kind", "sort_by", "winner"),
    [
        ("restaurant", "rating", 1),
        ("restaurant", "price", 2),
        ("restaurant", "eta", 2),
        ("menu", "rating", 1),
        ("menu", "price_asc", 2),
        ("menu", "price_desc", 1),
        ("menu", "prep_time", 2),
    ],
)
def test_explicit_sort_overrides_ranking(discover, kind, sort_by, winner):
    result, _ = discover(kind, ranking_mode="quality", sort_by=sort_by)

    assert result.items[0].id == expected_id(kind, winner)
    assert all(item.ranking is None for item in result.items)


@pytest.mark.parametrize("kind", ["restaurant", "menu"])
def test_eta_constraint_filters_before_scoring(discover, monkeypatch, kind):
    service, adapter_name = (
        (restaurant_search, "rank_restaurant")
        if kind == "restaurant"
        else (menu, "rank_dish")
    )
    spy = Mock(wraps=getattr(service, adapter_name))
    monkeypatch.setattr(service, adapter_name, spy)

    result, _ = discover(kind, max_eta_minutes=30, ranking_mode="quality")

    assert result.pagination.total == 1
    assert result.items[0].id == expected_id(kind, 2)
    assert spy.call_count == 1
    assert spy.call_args.args[0].id == expected_id(kind, 2)


@pytest.mark.parametrize("kind", ["restaurant", "menu"])
def test_safe_sort_does_not_mutate_existing_items(discover, kind):
    result, _ = discover(kind, ranking_mode="budget")
    original = [item.model_dump() for item in result.items]

    sorter = (
        restaurant_search.sort_restaurants
        if kind == "restaurant"
        else menu.sort_menu_items
    )
    reordered = sorter(result.items, "rating")

    assert all(item.ranking is None for item in reordered)
    assert [item.model_dump() for item in result.items] == original


@pytest.mark.parametrize("query_type", [MenuQuery, RestaurantSearchQuery])
@pytest.mark.parametrize("mode", ["unknown", "", None])
def test_invalid_ranking_mode_rejected(query_type, mode):
    with pytest.raises(ValidationError):
        query_type(ranking_mode=mode)


@pytest.mark.parametrize("query_type", [MenuQuery, RestaurantSearchQuery])
def test_guardian_preserves_strategy_and_enforces_restrictions(query_type):
    requested = query_type(
        ranking_mode="quality",
        diet="nonveg",
        exclude_allergens=["gluten"],
        max_price_paise=20000,
    )
    effective = enforce_food_filters(
        requested,
        stored=SafetyPreferences(
            diet="veg",
            allergens=frozenset({"peanut"}),
        ),
    )

    assert type(effective) is query_type
    assert effective.ranking_mode == "quality"
    assert effective.diet == "veg"
    assert effective.exclude_allergens == ["gluten", "peanut"]
    assert effective.max_price_paise == 20000
    assert requested.diet == "nonveg"


def test_restaurant_explains_aggregate_estimates(discover):
    result, _ = discover("restaurant")
    assert all(
        any(
            "may refer to different dishes" in reason for reason in item.ranking.reasons
        )
        for item in result.items
    )


@pytest.mark.parametrize("kind", ["restaurant", "menu"])
def test_order_uses_unrounded_score(discover, kind):
    result, _ = discover(kind)
    template = result.items[0]
    first_id = expected_id(kind, 1)
    second_id = expected_id(kind, 2)
    price_field = "min_matching_price_paise" if kind == "restaurant" else "price_paise"
    # A one-paise difference is too small to change the two-decimal
    # display score, but it must still affect full-precision ordering.
    expensive = template.model_copy(
        update={"id": first_id, price_field: 30001, "ranking": None}
    )
    affordable = template.model_copy(
        update={"id": second_id, price_field: 30000, "ranking": None}
    )
    sorter = (
        restaurant_search.sort_restaurants
        if kind == "restaurant"
        else menu.sort_menu_items
    )

    ranked = sorter([expensive, affordable], "recommended", mode="budget")

    assert [item.id for item in ranked] == [second_id, first_id]
    assert ranked[0].ranking.total_score > ranked[1].ranking.total_score
    assert ranked[0].ranking.score_out_of_100 == ranked[1].ranking.score_out_of_100
