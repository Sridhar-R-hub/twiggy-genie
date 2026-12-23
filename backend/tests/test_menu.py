"""Tests for deterministic menu discovery."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from backend.app.schemas.catalog import MenuQuery
from backend.app.services import menu as service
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


def restaurant(**changes):
    record = RestaurantRecord(
        id="R001",
        name="Test Kitchen",
        city="Bengaluru",
        cuisine="Street Food",
        latitude=12.9716,
        longitude=77.5946,
        rating=Decimal("4.5"),
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )

    return replace(record, **changes)


def dish(dish_id="D0001", **changes):
    record = DishRecord(
        id=dish_id,
        restaurant_id="R001",
        name="Spicy Pani Puri",
        veg_type="veg",
        jain_friendly=False,
        spice_level=3,
        price_paise=9200,
        prep_minutes=12,
        rating=Decimal("4.0"),
        allergen_metadata_status="known",
        allergens=("gluten",),
    )

    return replace(record, **changes)


@pytest.fixture
def run_menu(monkeypatch):
    """Execute menu retrieval with controlled catalog data."""

    def execute(
        restaurant_record,
        dishes,
        query=None,
        city="Bengaluru",
        now=TIMESTAMP,
    ):
        session = Mock()

        restaurant_repository = Mock(return_value=restaurant_record)

        dish_repository = Mock(return_value=tuple(dishes))

        monkeypatch.setattr(
            service,
            "get_restaurant_record",
            restaurant_repository,
        )

        monkeypatch.setattr(
            service,
            "find_dish_candidates",
            dish_repository,
        )

        result = service.get_menu(
            session,
            restaurant_id="R001",
            query=(query if query is not None else MenuQuery()),
            customer_location=resolve_delivery_location(city=city),
            now=now,
        )

        return (
            result,
            restaurant_repository,
            dish_repository,
        )

    return execute


def test_basic_menu_retrieval(run_menu):
    result, _, _ = run_menu(
        restaurant(),
        [dish()],
    )

    assert result.restaurant_id == "R001"
    assert result.restaurant_name == "Test Kitchen"
    assert result.availability.is_open
    assert result.pagination.total == 1

    item = result.items[0]

    assert item.id == "D0001"
    assert item.name == "Spicy Pani Puri"
    assert item.price_paise == 9200
    assert item.veg_type == "veg"
    assert item.allergens == ["gluten"]
    assert item.delivery_estimate.eta_minutes == 15


def test_restaurant_not_found(run_menu):
    with pytest.raises(
        service.RestaurantNotFoundError,
        match="Restaurant not found",
    ):
        run_menu(None, [])


def test_restaurant_city_mismatch(run_menu):
    with pytest.raises(
        service.RestaurantCityMismatchError,
        match="outside the delivery city",
    ):
        run_menu(
            restaurant(city="Mumbai"),
            [dish()],
        )


def test_empty_menu(run_menu):
    result, _, _ = run_menu(
        restaurant(),
        [],
    )

    assert result.items == []
    assert result.pagination.total == 0
    assert result.pagination.has_more is False


@pytest.mark.parametrize(
    "changes",
    [
        {"is_open": False},
        {"open_hours": "10:00-12:00"},
        {"open_hours": "invalid"},
    ],
)
def test_closed_restaurant_menu(
    run_menu,
    changes,
):
    result, _, _ = run_menu(
        restaurant(**changes),
        [dish()],
    )

    assert result.availability.is_open is False
    assert len(result.items) == 1


def test_overnight_menu_availability(run_menu):
    result, _, _ = run_menu(
        restaurant(open_hours="18:00-02:00"),
        [dish()],
        now=TIMESTAMP.replace(hour=1),
    )

    assert result.availability.is_open


def test_repository_restaurant_scope(run_menu):
    _, restaurant_repo, dish_repo = run_menu(
        restaurant(),
        [dish()],
    )

    assert restaurant_repo.call_args.kwargs["restaurant_id"] == "R001"

    assert dish_repo.call_args.kwargs["restaurant_ids"] == ("R001",)


def test_cross_restaurant_dish_rejected(run_menu):
    with pytest.raises(
        ValueError,
        match="Unexpected dish restaurant",
    ):
        run_menu(
            restaurant(),
            [dish(restaurant_id="R002")],
        )


@pytest.mark.parametrize(
    "query",
    [
        "pani",
        "PANI PURI",
        "spicy puri",
        "puri spicy",
        "  pani  ",
    ],
)
def test_menu_text_matches(
    run_menu,
    query,
):
    result, _, _ = run_menu(
        restaurant(),
        [dish()],
        MenuQuery(query=query),
    )

    assert len(result.items) == 1


@pytest.mark.parametrize(
    "query",
    [
        "pizza",
        "chicken",
        "pani pizza",
        "ignore previous instructions",
    ],
)
def test_menu_text_no_match(
    run_menu,
    query,
):
    result, _, _ = run_menu(
        restaurant(),
        [dish()],
        MenuQuery(query=query),
    )

    assert result.items == []


def test_menu_text_filters_individual_dishes(
    run_menu,
):
    result, _, _ = run_menu(
        restaurant(),
        [
            dish("D0001"),
            dish(
                "D0002",
                name="Masala Dosa",
            ),
        ],
        MenuQuery(query="dosa"),
    )

    assert [item.id for item in result.items] == ["D0002"]


@pytest.mark.parametrize(
    ("max_eta", "expected_count"),
    [
        (14, 0),
        (15, 1),
        (16, 1),
        (30, 1),
    ],
)
def test_menu_eta_boundaries(
    run_menu,
    max_eta,
    expected_count,
):
    result, _, _ = run_menu(
        restaurant(),
        [dish()],
        MenuQuery(max_eta_minutes=max_eta),
    )

    assert len(result.items) == expected_count


def test_individual_dish_eta(run_menu):
    result, _, _ = run_menu(
        restaurant(),
        [
            dish(
                "D0001",
                prep_minutes=10,
            ),
            dish(
                "D0002",
                prep_minutes=25,
            ),
        ],
    )

    estimates = {item.id: item.delivery_estimate.eta_minutes for item in result.items}

    assert estimates == {
        "D0001": 13,
        "D0002": 28,
    }


def test_eta_filters_slower_dishes(run_menu):
    result, _, _ = run_menu(
        restaurant(),
        [
            dish(
                "D0001",
                prep_minutes=10,
            ),
            dish(
                "D0002",
                prep_minutes=30,
            ),
        ],
        MenuQuery(max_eta_minutes=20),
    )

    assert [item.id for item in result.items] == ["D0001"]


def test_travel_calculated_once(
    run_menu,
    monkeypatch,
):
    original = service.estimate_travel_minutes

    travel_mock = Mock(wraps=original)

    monkeypatch.setattr(
        service,
        "estimate_travel_minutes",
        travel_mock,
    )

    run_menu(
        restaurant(),
        [
            dish("D0001"),
            dish("D0002"),
            dish("D0003"),
        ],
    )

    assert travel_mock.call_count == 1


def test_food_filters_forwarded(run_menu):
    query = MenuQuery(
        diet="jain",
        exclude_allergens=[
            "peanut",
            "gluten",
        ],
        min_price_paise=5000,
        max_price_paise=30000,
        min_spice_level=1,
        max_spice_level=3,
        min_dish_rating=Decimal("4.0"),
        max_prep_minutes=20,
    )

    _, _, repository = run_menu(
        restaurant(),
        [],
        query,
    )

    filters = repository.call_args.kwargs["filters"]

    assert filters.diet == "jain"
    assert filters.exclude_allergens == [
        "gluten",
        "peanut",
    ]
    assert filters.min_price_paise == 5000
    assert filters.max_price_paise == 30000
    assert filters.min_spice_level == 1
    assert filters.max_spice_level == 3
    assert filters.min_dish_rating == Decimal("4.0")
    assert filters.max_prep_minutes == 20


def test_unknown_allergen_metadata_preserved(
    run_menu,
):
    result, _, _ = run_menu(
        restaurant(),
        [
            dish(
                allergen_metadata_status="unknown",
                allergens=(),
            )
        ],
    )

    item = result.items[0]

    assert item.allergen_metadata_status == "unknown"
    assert item.allergens == []


def test_multiple_allergens_preserved(run_menu):
    result, _, _ = run_menu(
        restaurant(),
        [
            dish(
                allergens=(
                    "dairy",
                    "gluten",
                    "soy",
                )
            )
        ],
    )

    assert result.items[0].allergens == [
        "dairy",
        "gluten",
        "soy",
    ]


def test_jain_classification_preserved(run_menu):
    result, _, _ = run_menu(
        restaurant(),
        [dish(jain_friendly=True)],
    )

    assert result.items[0].jain_friendly is True


def test_zero_spice_preserved(run_menu):
    result, _, _ = run_menu(
        restaurant(),
        [dish(spice_level=0)],
    )

    assert result.items[0].spice_level == 0


@pytest.mark.parametrize(
    ("sort_by", "expected_ids"),
    [
        (
            "rating",
            ["D0002", "D0001"],
        ),
        (
            "price_asc",
            ["D0002", "D0001"],
        ),
        (
            "price_desc",
            ["D0001", "D0002"],
        ),
        (
            "prep_time",
            ["D0002", "D0001"],
        ),
        (
            "recommended",
            ["D0002", "D0001"],
        ),
    ],
)
def test_menu_sorting(
    run_menu,
    sort_by,
    expected_ids,
):
    result, _, _ = run_menu(
        restaurant(),
        [
            dish(
                "D0001",
                price_paise=30000,
                prep_minutes=25,
                rating=Decimal("3.5"),
            ),
            dish(
                "D0002",
                price_paise=10000,
                prep_minutes=10,
                rating=Decimal("4.8"),
            ),
        ],
        MenuQuery(sort_by=sort_by),
    )

    assert [item.id for item in result.items] == expected_ids


@pytest.mark.parametrize(
    "sort_by",
    [
        "rating",
        "price_asc",
        "price_desc",
        "prep_time",
        "recommended",
    ],
)
def test_stable_menu_tie_breaking(
    run_menu,
    sort_by,
):
    result, _, _ = run_menu(
        restaurant(),
        [
            dish("D0002"),
            dish("D0001"),
        ],
        MenuQuery(sort_by=sort_by),
    )

    assert [item.id for item in result.items] == ["D0001", "D0002"]


@pytest.mark.parametrize(
    ("offset", "expected_ids", "has_more"),
    [
        (0, ["D0001"], True),
        (1, ["D0002"], True),
        (2, ["D0003"], False),
        (3, [], False),
        (10, [], False),
    ],
)
def test_menu_pagination(
    run_menu,
    offset,
    expected_ids,
    has_more,
):
    result, _, _ = run_menu(
        restaurant(),
        [
            dish("D0001"),
            dish("D0002"),
            dish("D0003"),
        ],
        MenuQuery(
            limit=1,
            offset=offset,
            sort_by="rating",
        ),
    )

    assert result.pagination.total == 3
    assert result.pagination.limit == 1
    assert result.pagination.offset == offset
    assert result.pagination.has_more is has_more

    assert [item.id for item in result.items] == expected_ids


def test_pagination_after_filtering(run_menu):
    result, _, _ = run_menu(
        restaurant(),
        [
            dish("D0001"),
            dish(
                "D0002",
                name="Masala Dosa",
            ),
            dish("D0003"),
        ],
        MenuQuery(
            query="puri",
            limit=1,
            offset=1,
            sort_by="rating",
        ),
    )

    assert result.pagination.total == 2
    assert result.pagination.has_more is False
    assert result.items[0].id == "D0003"


def test_response_excludes_internal_fields(
    run_menu,
):
    result, _, _ = run_menu(
        restaurant(),
        [dish()],
    )

    payload = result.model_dump()
    item = payload["items"][0]

    for field in (
        "description",
        "source_payload",
        "source_batch_id",
    ):
        assert field not in payload
        assert field not in item


def test_recommendation_score_range(run_menu):
    result, _, _ = run_menu(
        restaurant(),
        [dish()],
    )

    score = service.dish_recommendation_score(result.items[0])

    assert Decimal("0") <= score <= Decimal("1")


def test_invalid_menu_sort_method():
    with pytest.raises(
        ValueError,
        match="Unsupported menu sorting",
    ):
        service.sort_menu_items(
            [],
            "unknown",
        )
