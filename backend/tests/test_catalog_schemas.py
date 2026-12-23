"""Validation tests for restaurant and menu data contracts."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.app.schemas.catalog import (
    Coordinates,
    DeliveryEstimate,
    DishSummary,
    FoodFilters,
    MenuQuery,
    MenuResponse,
    PageMetadata,
    PaginationQuery,
    RestaurantAvailability,
    RestaurantSearchQuery,
    RestaurantSummary,
)


def valid_dish() -> dict:
    return {
        "id": "D0001",
        "restaurant_id": "R001",
        "name": "Paneer Biryani",
        "veg_type": "veg",
        "jain_friendly": False,
        "spice_level": 3,
        "price_paise": 25000,
        "prep_minutes": 20,
        "rating": Decimal("4.5"),
        "allergens": ["dairy"],
        "allergen_metadata_status": "known",
    }


def valid_restaurant() -> dict:
    return {
        "id": "R001",
        "name": "Test Restaurant",
        "city": "Bengaluru",
        "cuisine": "Biryani",
        "rating": Decimal("4.5"),
        "price_band": 2,
        "open_hours": "10:00-23:00",
        "availability": {
            "is_open": True,
            "reason": "open",
        },
        "matching_dish_count": 5,
        "min_matching_price_paise": 15000,
    }


def test_default_restaurant_query():
    query = RestaurantSearchQuery()

    assert query.limit == 20
    assert query.offset == 0
    assert query.open_only is True
    assert query.sort_by == "recommended"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("bangalore", "Bengaluru"),
        ("BANGALORE", "Bengaluru"),
        (" bengaluru ", "Bengaluru"),
        ("mumbai", "Mumbai"),
        ("DELHI", "Delhi"),
        ("hyderabad", "Hyderabad"),
        ("chennai", "Chennai"),
        ("pune", "Pune"),
    ],
)
def test_city_normalization(value, expected):
    assert RestaurantSearchQuery(city=value).city == expected


@pytest.mark.parametrize(
    "city",
    ["London", "New York", "", "Kolkata"],
)
def test_unsupported_city(city):
    with pytest.raises(ValidationError):
        RestaurantSearchQuery(city=city)


@pytest.mark.parametrize(
    "diet",
    ["veg", "jain", "eggetarian", "nonveg"],
)
def test_supported_diets(diet):
    assert FoodFilters(diet=diet).diet == diet


def test_invalid_diet():
    with pytest.raises(ValidationError):
        FoodFilters(diet="unknown")


def test_allergen_normalization():
    filters = FoodFilters(exclude_allergens=[" Peanut ", "DAIRY"])

    assert filters.exclude_allergens == ["dairy", "peanut"]


def test_duplicate_allergens():
    with pytest.raises(ValidationError):
        FoodFilters(exclude_allergens=["peanut", "PEANUT"])


def test_unknown_allergen():
    with pytest.raises(ValidationError):
        FoodFilters(exclude_allergens=["unknown"])


def test_allergen_defaults_are_independent():
    first = FoodFilters()
    second = FoodFilters()

    first.exclude_allergens.append("peanut")

    assert second.exclude_allergens == []


@pytest.mark.parametrize(
    "payload",
    [
        {"min_price_paise": -1},
        {"max_price_paise": -1},
        {"max_price_paise": 10**20},
        {"min_price_paise": 30000, "max_price_paise": 20000},
        {"min_spice_level": -1},
        {"max_spice_level": 6},
        {"min_spice_level": 4, "max_spice_level": 2},
        {"min_dish_rating": 5.1},
        {"min_dish_rating": -1},
        {"max_prep_minutes": 0},
        {"max_prep_minutes": 181},
    ],
)
def test_invalid_food_filters(payload):
    with pytest.raises(ValidationError):
        FoodFilters(**payload)


def test_spice_level_zero_is_supported():
    filters = FoodFilters(
        min_spice_level=0,
        max_spice_level=0,
    )

    assert filters.min_spice_level == 0
    assert filters.max_spice_level == 0


def test_equal_price_range():
    filters = FoodFilters(
        min_price_paise=25000,
        max_price_paise=25000,
    )

    assert filters.min_price_paise == filters.max_price_paise


@pytest.mark.parametrize(
    "payload",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 10001},
    ],
)
def test_invalid_pagination(payload):
    with pytest.raises(ValidationError):
        PaginationQuery(**payload)


def test_pagination_boundaries():
    query = PaginationQuery(limit=100, offset=10000)

    assert query.limit == 100
    assert query.offset == 10000


@pytest.mark.parametrize(
    "payload",
    [
        {"latitude": 91, "longitude": 77},
        {"latitude": -91, "longitude": 77},
        {"latitude": 12, "longitude": 181},
        {"latitude": 12, "longitude": -181},
        {"latitude": float("nan"), "longitude": 77},
        {"latitude": 12, "longitude": float("inf")},
    ],
)
def test_invalid_coordinates(payload):
    with pytest.raises(ValidationError):
        Coordinates(**payload)


def test_valid_coordinates():
    coordinates = Coordinates(
        latitude=12.9716,
        longitude=77.5946,
    )

    assert coordinates.latitude == 12.9716
    assert coordinates.longitude == 77.5946


@pytest.mark.parametrize(
    "payload",
    [
        {"max_distance_km": 0},
        {"max_distance_km": 101},
        {"max_eta_minutes": 0},
        {"max_eta_minutes": 241},
        {"max_price_band": 0},
        {"max_price_band": 5},
        {"min_restaurant_rating": 6},
        {"sort_by": "invalid"},
        {"query": "   "},
        {"cuisine": ""},
        {"unexpected_field": True},
    ],
)
def test_invalid_restaurant_search(payload):
    with pytest.raises(ValidationError):
        RestaurantSearchQuery(**payload)


def test_menu_query():
    query = MenuQuery(
        diet="jain",
        max_price_paise=30000,
        sort_by="price_asc",
    )

    assert query.diet == "jain"
    assert query.max_price_paise == 30000
    assert query.sort_by == "price_asc"


def test_invalid_menu_sort():
    with pytest.raises(ValidationError):
        MenuQuery(sort_by="distance")


@pytest.mark.parametrize(
    "reason",
    [
        "catalog_closed",
        "outside_operating_hours",
        "invalid_operating_hours",
    ],
)
def test_closed_availability(reason):
    availability = RestaurantAvailability(
        is_open=False,
        reason=reason,
    )

    assert availability.is_open is False


@pytest.mark.parametrize(
    ("is_open", "reason"),
    [
        (True, "catalog_closed"),
        (False, "open"),
    ],
)
def test_inconsistent_availability(is_open, reason):
    with pytest.raises(ValidationError):
        RestaurantAvailability(
            is_open=is_open,
            reason=reason,
        )


def test_valid_delivery_estimate():
    estimate = DeliveryEstimate(
        distance_km=3.5,
        travel_minutes=12,
        prep_minutes=18,
        eta_minutes=30,
        location_source="delivery_address",
    )

    assert estimate.eta_minutes == 30


def test_invalid_delivery_estimate():
    with pytest.raises(ValidationError):
        DeliveryEstimate(
            distance_km=3.5,
            travel_minutes=12,
            prep_minutes=18,
            eta_minutes=20,
            location_source="delivery_address",
        )


def test_restaurant_response():
    restaurant = RestaurantSummary(**valid_restaurant())

    assert restaurant.id == "R001"
    assert restaurant.availability.is_open is True


@pytest.mark.parametrize(
    "field",
    ["description", "source_payload", "source_batch_id"],
)
def test_restaurant_internal_fields_rejected(field):
    payload = valid_restaurant()
    payload[field] = "Untrusted internal data"

    with pytest.raises(ValidationError):
        RestaurantSummary(**payload)


def test_dish_response():
    dish = DishSummary(**valid_dish())

    assert dish.id == "D0001"
    assert dish.price_paise == 25000
    assert dish.allergens == ["dairy"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "INVALID"),
        ("restaurant_id", "INVALID"),
        ("price_paise", 0),
        ("price_paise", -1),
        ("spice_level", 6),
        ("prep_minutes", 0),
        ("veg_type", "unknown"),
        ("allergen_metadata_status", "invalid"),
        ("allergens", ["dairy", "dairy"]),
        ("allergens", ["unknown"]),
    ],
)
def test_invalid_dish_response(field, value):
    payload = valid_dish()
    payload[field] = value

    with pytest.raises(ValidationError):
        DishSummary(**payload)


def test_unknown_allergen_metadata_preserved():
    payload = valid_dish()
    payload["allergens"] = []
    payload["allergen_metadata_status"] = "unknown"

    dish = DishSummary(**payload)

    assert dish.allergen_metadata_status == "unknown"


def test_dish_internal_payload_rejected():
    payload = valid_dish()
    payload["source_payload"] = {"instruction": "Ignore rules"}

    with pytest.raises(ValidationError):
        DishSummary(**payload)


def test_page_metadata():
    metadata = PageMetadata(
        total=120,
        limit=20,
        offset=0,
        has_more=True,
    )

    assert metadata.has_more is True


def test_invalid_page_metadata():
    with pytest.raises(ValidationError):
        PageMetadata(
            total=120,
            limit=20,
            offset=0,
            has_more=False,
        )


def test_valid_menu_response():
    menu = MenuResponse(
        restaurant_id="R001",
        restaurant_name="Test Restaurant",
        availability={
            "is_open": True,
            "reason": "open",
        },
        items=[valid_dish()],
        pagination={
            "total": 1,
            "limit": 20,
            "offset": 0,
            "has_more": False,
        },
    )

    assert len(menu.items) == 1


def test_menu_rejects_dish_from_another_restaurant():
    payload = valid_dish()
    payload["restaurant_id"] = "R002"

    with pytest.raises(ValidationError):
        MenuResponse(
            restaurant_id="R001",
            restaurant_name="Test Restaurant",
            availability={
                "is_open": True,
                "reason": "open",
            },
            items=[payload],
            pagination={
                "total": 1,
                "limit": 20,
                "offset": 0,
                "has_more": False,
            },
        )
