"""Geospatial distance and deterministic delivery estimation."""

from dataclasses import dataclass
from math import asin, ceil, cos, isfinite, radians, sin, sqrt
from types import MappingProxyType

from backend.app.schemas.catalog import (
    Coordinates,
    DeliveryEstimate,
    LocationSource,
    RestaurantSearchQuery,
)

EARTH_RADIUS_KM = 6371.0088

CITY_CENTERS = MappingProxyType(
    {
        "Bengaluru": (12.9716, 77.5946),
        "Mumbai": (19.0760, 72.8777),
        "Delhi": (28.6139, 77.2090),
        "Hyderabad": (17.3850, 78.4867),
        "Chennai": (13.0827, 80.2707),
        "Pune": (18.5204, 73.8567),
    }
)


class LocationResolutionError(ValueError):
    """Delivery location cannot be resolved safely."""


@dataclass(frozen=True, slots=True)
class DeliveryPolicy:
    """Configurable delivery simulation assumptions."""

    road_multiplier: float = 1.25
    average_speed_kmph: float = 20.0
    handling_buffer_minutes: int = 3

    def __post_init__(self) -> None:
        if (
            isinstance(self.road_multiplier, bool)
            or not isfinite(self.road_multiplier)
            or not 1 <= self.road_multiplier <= 3
        ):
            raise ValueError("Invalid road-distance multiplier.")

        if (
            isinstance(self.average_speed_kmph, bool)
            or not isfinite(self.average_speed_kmph)
            or not 1 <= self.average_speed_kmph <= 100
        ):
            raise ValueError("Invalid average delivery speed.")

        if (
            type(self.handling_buffer_minutes) is not int
            or not 0 <= self.handling_buffer_minutes <= 60
        ):
            raise ValueError("Invalid handling buffer.")


DEFAULT_DELIVERY_POLICY = DeliveryPolicy()


@dataclass(frozen=True, slots=True)
class ResolvedLocation:
    """Resolved location and its source."""

    city: str
    latitude: float
    longitude: float
    source: LocationSource

    def __post_init__(self) -> None:
        if self.city not in CITY_CENTERS:
            raise LocationResolutionError("Unsupported city.")

        if self.source not in (
            "delivery_address",
            "city_center",
        ):
            raise LocationResolutionError("Invalid location source.")

        Coordinates(
            latitude=self.latitude,
            longitude=self.longitude,
        )

    @property
    def coordinates(self) -> Coordinates:
        """Return validated coordinates."""
        return Coordinates(
            latitude=self.latitude,
            longitude=self.longitude,
        )


def normalize_city(city: str) -> str:
    """Normalize a supported catalog city."""
    if not isinstance(city, str):
        raise LocationResolutionError("A valid city is required.")

    try:
        normalized = RestaurantSearchQuery(city=city).city
    except ValueError:
        raise LocationResolutionError("Unsupported delivery city.") from None

    if normalized is None:
        raise LocationResolutionError("A city is required.")

    return normalized


def resolve_delivery_location(
    *,
    city: str,
    address_city: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
) -> ResolvedLocation:
    """Prefer matching address coordinates over city-center fallback.

    Address ownership must be verified by the calling service.
    """
    normalized_city = normalize_city(city)

    if (latitude is None) != (longitude is None):
        raise LocationResolutionError("Both address coordinates must be provided.")

    if latitude is not None and longitude is not None:
        if address_city is None:
            raise LocationResolutionError("Address city is required with coordinates.")

        normalized_address_city = normalize_city(address_city)

        if normalized_address_city == normalized_city:
            coordinates = Coordinates(
                latitude=latitude,
                longitude=longitude,
            )

            return ResolvedLocation(
                city=normalized_city,
                latitude=coordinates.latitude,
                longitude=coordinates.longitude,
                source="delivery_address",
            )

    center_latitude, center_longitude = CITY_CENTERS[normalized_city]

    return ResolvedLocation(
        city=normalized_city,
        latitude=center_latitude,
        longitude=center_longitude,
        source="city_center",
    )


def haversine_distance_km(
    origin: Coordinates,
    destination: Coordinates,
) -> float:
    """Calculate great-circle distance in kilometers."""
    origin = Coordinates.model_validate(origin.model_dump())
    destination = Coordinates.model_validate(destination.model_dump())

    lat1 = radians(origin.latitude)
    lat2 = radians(destination.latitude)

    delta_lat = radians(destination.latitude - origin.latitude)
    delta_lon = radians(destination.longitude - origin.longitude)

    a = sin(delta_lat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lon / 2) ** 2

    # Prevent floating-point errors near antipodal points.
    a = min(1.0, max(0.0, a))

    return 2 * EARTH_RADIUS_KM * asin(sqrt(a))


def estimate_travel_minutes(
    distance_km: float,
    *,
    policy: DeliveryPolicy = DEFAULT_DELIVERY_POLICY,
) -> int:
    """Estimate travel time including the handling buffer."""
    if isinstance(distance_km, bool) or not isfinite(distance_km) or distance_km < 0:
        raise ValueError("Distance must be finite and nonnegative.")

    estimated_road_distance = distance_km * policy.road_multiplier

    travel_minutes = ceil(estimated_road_distance / policy.average_speed_kmph * 60)

    return travel_minutes + policy.handling_buffer_minutes


def estimate_delivery(
    *,
    restaurant_coordinates: Coordinates,
    customer_location: ResolvedLocation,
    prep_minutes: int,
    policy: DeliveryPolicy = DEFAULT_DELIVERY_POLICY,
) -> DeliveryEstimate:
    """Build a validated delivery estimate for a menu item."""
    if type(prep_minutes) is not int or prep_minutes <= 0:
        raise ValueError("Preparation time must be a positive integer.")

    distance = haversine_distance_km(
        restaurant_coordinates,
        customer_location.coordinates,
    )

    travel_minutes = estimate_travel_minutes(
        distance,
        policy=policy,
    )

    return DeliveryEstimate(
        distance_km=distance,
        travel_minutes=travel_minutes,
        prep_minutes=prep_minutes,
        eta_minutes=prep_minutes + travel_minutes,
        location_source=customer_location.source,
    )
