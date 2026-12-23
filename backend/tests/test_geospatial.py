"""Tests for geographic distance and delivery estimates."""

from math import pi

import pytest
from pydantic import ValidationError

from backend.app.schemas.catalog import Coordinates
from backend.app.services.geospatial import (
    CITY_CENTERS,
    EARTH_RADIUS_KM,
    DeliveryPolicy,
    LocationResolutionError,
    ResolvedLocation,
    estimate_delivery,
    estimate_travel_minutes,
    haversine_distance_km,
    normalize_city,
    resolve_delivery_location,
)


def coordinates(
    latitude: float,
    longitude: float,
) -> Coordinates:
    return Coordinates(
        latitude=latitude,
        longitude=longitude,
    )


@pytest.mark.parametrize(
    ("city", "expected"),
    [
        ("bangalore", "Bengaluru"),
        (" BENGALURU ", "Bengaluru"),
        ("mumbai", "Mumbai"),
        ("DELHI", "Delhi"),
        ("hyderabad", "Hyderabad"),
        ("chennai", "Chennai"),
        ("pune", "Pune"),
    ],
)
def test_city_normalization(city, expected):
    assert normalize_city(city) == expected


@pytest.mark.parametrize(
    "city",
    ["London", "Kolkata", "", None, 123],
)
def test_invalid_city(city):
    with pytest.raises(LocationResolutionError):
        normalize_city(city)


@pytest.mark.parametrize("city", list(CITY_CENTERS))
def test_city_center_fallback(city):
    location = resolve_delivery_location(city=city)

    assert location.city == city
    assert location.source == "city_center"

    assert (
        location.latitude,
        location.longitude,
    ) == CITY_CENTERS[city]


def test_matching_address_coordinates():
    location = resolve_delivery_location(
        city="Bengaluru",
        address_city="bangalore",
        latitude=12.9352,
        longitude=77.6245,
    )

    assert location.source == "delivery_address"
    assert location.latitude == 12.9352
    assert location.longitude == 77.6245


def test_different_city_address_uses_fallback():
    location = resolve_delivery_location(
        city="Mumbai",
        address_city="Bengaluru",
        latitude=12.9352,
        longitude=77.6245,
    )

    assert location.city == "Mumbai"
    assert location.source == "city_center"


def test_address_without_coordinates():
    location = resolve_delivery_location(
        city="Bengaluru",
        address_city="Bengaluru",
    )

    assert location.source == "city_center"


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [
        (12.9, None),
        (None, 77.5),
    ],
)
def test_incomplete_address_coordinates(
    latitude,
    longitude,
):
    with pytest.raises(LocationResolutionError):
        resolve_delivery_location(
            city="Bengaluru",
            address_city="Bengaluru",
            latitude=latitude,
            longitude=longitude,
        )


def test_coordinates_without_address_city():
    with pytest.raises(LocationResolutionError):
        resolve_delivery_location(
            city="Bengaluru",
            latitude=12.9,
            longitude=77.5,
        )


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [
        (91, 77),
        (-91, 77),
        (12, 181),
        (12, -181),
        (float("nan"), 77),
        (12, float("inf")),
    ],
)
def test_invalid_address_coordinates(
    latitude,
    longitude,
):
    with pytest.raises(ValidationError):
        resolve_delivery_location(
            city="Bengaluru",
            address_city="Bengaluru",
            latitude=latitude,
            longitude=longitude,
        )


def test_invalid_location_source():
    with pytest.raises(LocationResolutionError):
        ResolvedLocation(
            city="Bengaluru",
            latitude=12.9,
            longitude=77.5,
            source="unknown",
        )


def test_identical_coordinates():
    point = coordinates(12.9716, 77.5946)

    assert haversine_distance_km(point, point) == 0


def test_one_degree_at_equator():
    distance = haversine_distance_km(
        coordinates(0, 0),
        coordinates(0, 1),
    )

    assert distance == pytest.approx(
        111.195,
        abs=0.01,
    )


def test_distance_symmetry():
    first = coordinates(12.9716, 77.5946)
    second = coordinates(12.9352, 77.6245)

    assert haversine_distance_km(
        first,
        second,
    ) == pytest.approx(haversine_distance_km(second, first))


def test_antipodal_coordinates():
    distance = haversine_distance_km(
        coordinates(0, 0),
        coordinates(0, 180),
    )

    assert distance == pytest.approx(pi * EARTH_RADIUS_KM)


def test_international_date_line():
    distance = haversine_distance_km(
        coordinates(0, 179.9),
        coordinates(0, -179.9),
    )

    assert distance == pytest.approx(
        22.239,
        abs=0.01,
    )


def test_bengaluru_to_mumbai_distance():
    distance = haversine_distance_km(
        coordinates(*CITY_CENTERS["Bengaluru"]),
        coordinates(*CITY_CENTERS["Mumbai"]),
    )

    assert 800 < distance < 900


def test_mutated_invalid_coordinates_rejected():
    origin = coordinates(12.9, 77.5)
    origin.latitude = 100

    with pytest.raises(ValidationError):
        haversine_distance_km(
            origin,
            coordinates(12.8, 77.6),
        )


@pytest.mark.parametrize(
    ("distance", "expected"),
    [
        (0, 3),
        (1, 7),
        (2, 11),
        (3, 15),
        (4, 18),
        (5, 22),
        (10, 41),
    ],
)
def test_default_travel_estimation(
    distance,
    expected,
):
    assert estimate_travel_minutes(distance) == expected


@pytest.mark.parametrize(
    "distance",
    [
        -1,
        float("nan"),
        float("inf"),
        float("-inf"),
        True,
    ],
)
def test_invalid_distance(distance):
    with pytest.raises(ValueError):
        estimate_travel_minutes(distance)


@pytest.mark.parametrize(
    "payload",
    [
        {"road_multiplier": 0.5},
        {"road_multiplier": 4},
        {"road_multiplier": float("nan")},
        {"road_multiplier": True},
        {"average_speed_kmph": 0},
        {"average_speed_kmph": -10},
        {"average_speed_kmph": 101},
        {"average_speed_kmph": float("inf")},
        {"average_speed_kmph": True},
        {"handling_buffer_minutes": -1},
        {"handling_buffer_minutes": 61},
        {"handling_buffer_minutes": 2.5},
        {"handling_buffer_minutes": True},
    ],
)
def test_invalid_delivery_policy(payload):
    with pytest.raises(ValueError):
        DeliveryPolicy(**payload)


def test_custom_delivery_policy():
    policy = DeliveryPolicy(
        road_multiplier=1,
        average_speed_kmph=30,
        handling_buffer_minutes=0,
    )

    assert (
        estimate_travel_minutes(
            5,
            policy=policy,
        )
        == 10
    )


def test_delivery_estimate():
    location = resolve_delivery_location(city="Bengaluru")

    result = estimate_delivery(
        restaurant_coordinates=coordinates(
            location.latitude,
            location.longitude,
        ),
        customer_location=location,
        prep_minutes=15,
    )

    assert result.distance_km == 0
    assert result.travel_minutes == 3
    assert result.prep_minutes == 15
    assert result.eta_minutes == 18
    assert result.location_source == "city_center"


def test_delivery_estimate_with_address():
    location = resolve_delivery_location(
        city="Bengaluru",
        address_city="Bengaluru",
        latitude=12.9352,
        longitude=77.6245,
    )

    result = estimate_delivery(
        restaurant_coordinates=coordinates(
            12.9716,
            77.5946,
        ),
        customer_location=location,
        prep_minutes=20,
    )

    assert result.distance_km > 0
    assert result.travel_minutes > 3
    assert result.eta_minutes == (result.prep_minutes + result.travel_minutes)
    assert result.location_source == "delivery_address"


@pytest.mark.parametrize(
    "prep_minutes",
    [0, -1, True, 2.5, None],
)
def test_invalid_preparation_time(prep_minutes):
    location = resolve_delivery_location(city="Bengaluru")

    with pytest.raises(ValueError):
        estimate_delivery(
            restaurant_coordinates=location.coordinates,
            customer_location=location,
            prep_minutes=prep_minutes,
        )


def test_longer_distance_increases_travel_time():
    assert estimate_travel_minutes(10) > estimate_travel_minutes(2)


def test_city_centers_are_immutable():
    with pytest.raises(TypeError):
        CITY_CENTERS["Unknown"] = (0, 0)
