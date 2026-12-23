"""HTTP-only catalog request contracts."""

from uuid import UUID

from pydantic import field_validator

from backend.app.schemas.catalog import (
    CatalogModel,
    CityType,
    MenuQuery,
    RestaurantSearchQuery,
)


class CatalogLocationQuery(CatalogModel):
    """Select an owned address or a supported discovery city."""

    city: CityType | None = None
    address_id: UUID | None = None

    @field_validator("city", mode="before")
    @classmethod
    def normalize_delivery_city(cls, value: object) -> object:
        return RestaurantSearchQuery.normalize_city(value)


class RestaurantSearchRequest(RestaurantSearchQuery):
    """Restaurant discovery filters plus an optional owned address."""

    address_id: UUID | None = None


class MenuRequest(MenuQuery, CatalogLocationQuery):
    """Menu filters with HTTP delivery-location selection."""
