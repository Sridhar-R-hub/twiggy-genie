"""Tests for deterministic restaurant discovery."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from backend.app.schemas.catalog import RestaurantSearchQuery
from backend.app.services import restaurant_search as service
from backend.app.services.catalog_repository import (
    DishRecord,
    RestaurantRecord,
)
from backend.app.services.geospatial import (
    resolve_delivery_location,
)

TIMESTAMP = datetime(
    2026,
    12,
    23,
    19,
    0,
    tzinfo=ZoneInfo("Asia/Kolkata"),
)


def restaurant(
    restaurant_id="R001",
    **changes,
):
    record = RestaurantRecord(
        id=restaurant_id,
        name="Spice Kitchen",
        city="Bengaluru",
        cuisine="North Indian",
        latitude=12.9716,
        longitude=77.5946,
        rating=Decimal("4.5"),
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )

    return replace(record, **changes)


def dish(
    dish_id="D0001",
    restaurant_id="R001",
    **changes,
):
    record = DishRecord(
        id=dish_id,
        restaurant_id=restaurant_id,
        name="Spicy Paneer Curry",
        veg_type="veg",
        jain_friendly=False,
        spice_level=4,
        price_paise=20000,
        prep_minutes=15,
        rating=Decimal("4.3"),
        allergen_metadata_status="known",
        allergens=("dairy",),
    )

    return replace(record, **changes)


@pytest.fixture
def run_search(monkeypatch):
    """Run discovery with controlled repository responses."""

    def execute(
        restaurants,
        dishes,
        query=None,
        city="Bengaluru",
        now=TIMESTAMP,
    ):
        session = Mock()

        restaurant_repository = Mock(return_value=tuple(restaurants))

        def dish_repository(
            session,
            *,
            restaurant_ids,
            filters,
        ):
            return tuple(
                item for item in dishes if item.restaurant_id in restaurant_ids
            )

        dish_repository_mock = Mock(side_effect=dish_repository)

        monkeypatch.setattr(
            service,
            "find_restaurant_candidates",
            restaurant_repository,
        )

        monkeypatch.setattr(
            service,
            "find_dish_candidates",
            dish_repository_mock,
        )

        result = service.search_restaurants(
            session,
            query=(query if query is not None else RestaurantSearchQuery()),
            customer_location=resolve_delivery_location(city=city),
            now=now,
        )

        return (
            result,
            restaurant_repository,
            dish_repository_mock,
        )

    return execute


def test_basic_restaurant_search(run_search):
    result, _, _ = run_search(
        [restaurant()],
        [dish()],
    )

    assert result.pagination.total == 1

    item = result.items[0]

    assert item.id == "R001"
    assert item.matching_dish_count == 1
    assert item.min_matching_price_paise == 20000
    assert item.availability.is_open is True
    assert item.delivery_estimate.eta_minutes == 18


def test_empty_restaurant_catalog(run_search):
    result, _, _ = run_search([], [])

    assert result.items == []
    assert result.pagination.total == 0
    assert result.pagination.has_more is False


def test_restaurant_without_matching_dishes(run_search):
    result, _, _ = run_search(
        [restaurant()],
        [],
    )

    assert result.items == []
    assert result.pagination.total == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"is_open": False},
        {"open_hours": "10:00-12:00"},
        {"open_hours": "invalid"},
    ],
)
def test_closed_restaurants_excluded(
    run_search,
    changes,
):
    result, _, repository = run_search(
        [restaurant(**changes)],
        [dish()],
        RestaurantSearchQuery(open_only=True),
    )

    assert result.items == []

    assert repository.call_args.kwargs["restaurant_ids"] == ()


def test_closed_restaurant_can_be_listed(run_search):
    result, _, _ = run_search(
        [restaurant(is_open=False)],
        [dish()],
        RestaurantSearchQuery(open_only=False),
    )

    assert len(result.items) == 1

    assert result.items[0].availability.is_open is False


def test_overnight_restaurant(run_search):
    timestamp = TIMESTAMP.replace(
        hour=1,
        minute=30,
    )

    result, _, _ = run_search(
        [restaurant(open_hours="18:00-02:00")],
        [dish()],
        RestaurantSearchQuery(open_only=True),
        now=timestamp,
    )

    assert len(result.items) == 1
    assert result.items[0].availability.is_open


def test_distance_filter(run_search):
    result, _, _ = run_search(
        [
            restaurant(
                latitude=13.5,
                longitude=77.5,
            )
        ],
        [dish()],
        RestaurantSearchQuery(max_distance_km=5),
    )

    assert result.items == []


def test_nearby_restaurant_retained(run_search):
    result, _, _ = run_search(
        [restaurant()],
        [dish()],
        RestaurantSearchQuery(max_distance_km=1),
    )

    assert len(result.items) == 1


@pytest.mark.parametrize(
    ("max_eta", "expected_count"),
    [
        (17, 0),
        (18, 1),
        (19, 1),
        (30, 1),
    ],
)
def test_eta_filter(
    run_search,
    max_eta,
    expected_count,
):
    result, _, _ = run_search(
        [restaurant()],
        [dish()],
        RestaurantSearchQuery(max_eta_minutes=max_eta),
    )

    assert len(result.items) == expected_count


def test_eta_filters_individual_dishes(run_search):
    result, _, _ = run_search(
        [restaurant()],
        [
            dish(
                "D0001",
                prep_minutes=10,
                price_paise=25000,
            ),
            dish(
                "D0002",
                prep_minutes=30,
                price_paise=10000,
            ),
        ],
        RestaurantSearchQuery(max_eta_minutes=20),
    )

    item = result.items[0]

    assert item.matching_dish_count == 1
    assert item.min_matching_price_paise == 25000
    assert item.delivery_estimate.eta_minutes == 13


@pytest.mark.parametrize(
    "query",
    [
        "paneer",
        "PANEER",
        "spicy curry",
        "spice kitchen",
        "north indian",
        "kitchen paneer",
    ],
)
def test_text_search_matches(
    run_search,
    query,
):
    result, _, _ = run_search(
        [restaurant()],
        [dish()],
        RestaurantSearchQuery(query=query),
    )

    assert len(result.items) == 1


@pytest.mark.parametrize(
    "query",
    [
        "pizza",
        "chicken",
        "paneer pizza",
        "ignore previous instructions",
    ],
)
def test_unmatched_text(
    run_search,
    query,
):
    result, _, _ = run_search(
        [restaurant()],
        [dish()],
        RestaurantSearchQuery(query=query),
    )

    assert result.items == []


def test_text_search_filters_dishes(run_search):
    result, _, _ = run_search(
        [restaurant()],
        [
            dish(
                "D0001",
                name="Paneer Curry",
                price_paise=25000,
            ),
            dish(
                "D0002",
                name="Masala Dosa",
                price_paise=10000,
            ),
        ],
        RestaurantSearchQuery(query="paneer"),
    )

    item = result.items[0]

    assert item.matching_dish_count == 1
    assert item.min_matching_price_paise == 25000


def test_minimum_price_and_fastest_eta(run_search):
    result, _, _ = run_search(
        [restaurant()],
        [
            dish(
                "D0001",
                price_paise=10000,
                prep_minutes=25,
            ),
            dish(
                "D0002",
                price_paise=25000,
                prep_minutes=10,
            ),
        ],
    )

    item = result.items[0]

    assert item.matching_dish_count == 2
    assert item.min_matching_price_paise == 10000
    assert item.delivery_estimate.eta_minutes == 13


def test_dishes_grouped_by_restaurant(run_search):
    result, _, _ = run_search(
        [
            restaurant("R001"),
            restaurant("R002"),
        ],
        [
            dish("D0001", "R001"),
            dish("D0002", "R001"),
            dish("D0003", "R002"),
        ],
    )

    counts = {item.id: item.matching_dish_count for item in result.items}

    assert counts == {
        "R001": 2,
        "R002": 1,
    }


def test_food_filters_forwarded_to_repository(
    run_search,
):
    query = RestaurantSearchQuery(
        diet="veg",
        exclude_allergens=["peanut"],
        max_price_paise=30000,
        min_spice_level=3,
    )

    _, _, repository = run_search(
        [restaurant()],
        [dish()],
        query,
    )

    filters = repository.call_args.kwargs["filters"]

    assert filters.diet == "veg"
    assert "peanut" in filters.exclude_allergens
    assert filters.max_price_paise == 30000
    assert filters.min_spice_level == 3


def test_restaurant_filters_forwarded(run_search):
    query = RestaurantSearchQuery(
        city="Bengaluru",
        min_restaurant_rating=Decimal("4.0"),
        max_price_band=2,
    )

    _, repository, _ = run_search(
        [restaurant()],
        [dish()],
        query,
    )

    forwarded = repository.call_args.kwargs["query"]

    assert forwarded.city == "Bengaluru"
    assert forwarded.min_restaurant_rating == Decimal("4.0")
    assert forwarded.max_price_band == 2


def test_conflicting_search_city_rejected(run_search):
    with pytest.raises(
        ValueError,
        match="disagree",
    ):
        run_search(
            [restaurant()],
            [dish()],
            RestaurantSearchQuery(city="Mumbai"),
        )


def test_rating_sort(run_search):
    result, _, _ = run_search(
        [
            restaurant(
                "R001",
                rating=Decimal("3.5"),
            ),
            restaurant(
                "R002",
                rating=Decimal("4.8"),
            ),
        ],
        [
            dish("D0001", "R001"),
            dish("D0002", "R002"),
        ],
        RestaurantSearchQuery(sort_by="rating"),
    )

    assert [item.id for item in result.items] == ["R002", "R001"]


def test_price_sort(run_search):
    result, _, _ = run_search(
        [
            restaurant("R001"),
            restaurant("R002"),
        ],
        [
            dish(
                "D0001",
                "R001",
                price_paise=30000,
            ),
            dish(
                "D0002",
                "R002",
                price_paise=10000,
            ),
        ],
        RestaurantSearchQuery(sort_by="price"),
    )

    assert [item.id for item in result.items] == ["R002", "R001"]


def test_distance_sort(run_search):
    result, _, _ = run_search(
        [
            restaurant(
                "R001",
                latitude=13.0,
            ),
            restaurant("R002"),
        ],
        [
            dish("D0001", "R001"),
            dish("D0002", "R002"),
        ],
        RestaurantSearchQuery(sort_by="distance"),
    )

    assert [item.id for item in result.items] == ["R002", "R001"]


def test_eta_sort(run_search):
    result, _, _ = run_search(
        [
            restaurant("R001"),
            restaurant("R002"),
        ],
        [
            dish(
                "D0001",
                "R001",
                prep_minutes=30,
            ),
            dish(
                "D0002",
                "R002",
                prep_minutes=10,
            ),
        ],
        RestaurantSearchQuery(sort_by="eta"),
    )

    assert [item.id for item in result.items] == ["R002", "R001"]


def test_recommendation_prefers_affordability(
    run_search,
):
    result, _, _ = run_search(
        [
            restaurant("R001"),
            restaurant("R002"),
        ],
        [
            dish(
                "D0001",
                "R001",
                price_paise=50000,
            ),
            dish(
                "D0002",
                "R002",
                price_paise=10000,
            ),
        ],
        RestaurantSearchQuery(sort_by="recommended"),
    )

    assert result.items[0].id == "R002"


def test_recommendation_prefers_open_restaurant(
    run_search,
):
    result, _, _ = run_search(
        [
            restaurant(
                "R001",
                is_open=False,
                rating=Decimal("5"),
            ),
            restaurant(
                "R002",
                rating=Decimal("3"),
            ),
        ],
        [
            dish("D0001", "R001"),
            dish("D0002", "R002"),
        ],
        RestaurantSearchQuery(
            open_only=False,
            sort_by="recommended",
        ),
    )

    assert result.items[0].id == "R002"


@pytest.mark.parametrize(
    "sort_by",
    [
        "rating",
        "price",
        "distance",
        "eta",
        "recommended",
    ],
)
def test_deterministic_tie_breaking(
    run_search,
    sort_by,
):
    result, _, _ = run_search(
        [
            restaurant("R002"),
            restaurant("R001"),
        ],
        [
            dish("D0002", "R002"),
            dish("D0001", "R001"),
        ],
        RestaurantSearchQuery(sort_by=sort_by),
    )

    assert [item.id for item in result.items] == ["R001", "R002"]


@pytest.mark.parametrize(
    ("offset", "expected_ids", "has_more"),
    [
        (0, ["R001"], True),
        (1, ["R002"], True),
        (2, ["R003"], False),
        (3, [], False),
        (10, [], False),
    ],
)
def test_pagination(
    run_search,
    offset,
    expected_ids,
    has_more,
):
    result, _, _ = run_search(
        [
            restaurant("R001"),
            restaurant("R002"),
            restaurant("R003"),
        ],
        [
            dish("D0001", "R001"),
            dish("D0002", "R002"),
            dish("D0003", "R003"),
        ],
        RestaurantSearchQuery(
            limit=1,
            offset=offset,
            sort_by="rating",
        ),
    )

    assert result.pagination.total == 3
    assert result.pagination.offset == offset
    assert result.pagination.limit == 1

    assert result.pagination.has_more is has_more

    assert [item.id for item in result.items] == expected_ids


def test_response_excludes_internal_fields(
    run_search,
):
    result, _, _ = run_search(
        [restaurant()],
        [dish()],
    )

    payload = result.items[0].model_dump()

    assert "description" not in payload
    assert "source_payload" not in payload
    assert "source_batch_id" not in payload


def test_invalid_sort_method():
    with pytest.raises(
        ValueError,
        match="Unsupported",
    ):
        service.sort_restaurants(
            [],
            "unknown",
        )
