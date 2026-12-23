"""Authenticated restaurant discovery, details, and menu endpoints."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Query

from backend.app.api.catalog_location import resolve_catalog_location
from backend.app.api.dependencies import CurrentUser, DbSession
from backend.app.core.exceptions import ApplicationError
from backend.app.schemas.catalog import (
    DishSummary,
    MenuQuery,
    MenuResponse,
    RestaurantId,
    RestaurantSearchQuery,
    RestaurantSearchResponse,
    RestaurantSummary,
)
from backend.app.schemas.catalog_api import (
    CatalogLocationQuery,
    MenuRequest,
    RestaurantSearchRequest,
)
from backend.app.services.availability import current_utc_time
from backend.app.services.catalog_repository import get_restaurant_record
from backend.app.services.menu import (
    RestaurantCityMismatchError,
    RestaurantNotFoundError,
)
from backend.app.services.protected_discovery import (
    DiscoverySafetyError,
    get_menu_for_user,
    search_restaurants_for_user,
)
from backend.app.services.user_preferences import UserPreferencesNotFoundError

router = APIRouter(prefix="/api/restaurants", tags=["catalog"])


@contextmanager
def _discovery_errors() -> Iterator[None]:
    """Map expected domain failures to the existing safe API error envelope."""
    try:
        yield
    except RestaurantNotFoundError:
        raise ApplicationError(
            "Restaurant not found.",
            status_code=404,
            code="restaurant_not_found",
        ) from None
    except RestaurantCityMismatchError:
        raise ApplicationError(
            "Restaurant is outside the selected delivery city.",
            status_code=422,
            code="restaurant_city_mismatch",
        ) from None
    except UserPreferencesNotFoundError:
        raise ApplicationError(
            "Complete your profile before discovering restaurants.",
            status_code=409,
            code="profile_required",
        ) from None
    except DiscoverySafetyError:
        raise ApplicationError(
            "Discovery results could not be verified.",
            status_code=503,
            code="discovery_safety_failed",
        ) from None


@router.get(
    "/search",
    response_model=RestaurantSearchResponse,
    include_in_schema=False,
)
@router.get("", response_model=RestaurantSearchResponse)
def list_restaurants(
    params: Annotated[RestaurantSearchRequest, Query()],
    user: CurrentUser,
    session: DbSession,
) -> RestaurantSearchResponse:
    """Discover restaurants using authenticated food preferences and SmartRank."""
    with _discovery_errors():
        location = resolve_catalog_location(
            session,
            user_id=user.id,
            city=params.city,
            address_id=params.address_id,
        )
        query = RestaurantSearchQuery.model_validate(
            params.model_dump(exclude={"address_id"})
        )
        return search_restaurants_for_user(
            session,
            user_id=user.id,
            query=query,
            customer_location=location,
        )


@router.get("/{restaurant_id}/menu", response_model=MenuResponse)
def read_menu(
    restaurant_id: RestaurantId,
    params: Annotated[MenuRequest, Query()],
    user: CurrentUser,
    session: DbSession,
) -> MenuResponse:
    """Return only menu items allowed by the authenticated Guardian preferences."""
    with _discovery_errors():
        location = resolve_catalog_location(
            session,
            user_id=user.id,
            city=params.city,
            address_id=params.address_id,
        )
        query = MenuQuery.model_validate(
            params.model_dump(exclude={"address_id", "city"})
        )
        return get_menu_for_user(
            session,
            user_id=user.id,
            restaurant_id=restaurant_id,
            query=query,
            customer_location=location,
        )


@router.get("/{restaurant_id}", response_model=RestaurantSummary)
def read_restaurant(
    restaurant_id: RestaurantId,
    params: Annotated[CatalogLocationQuery, Query()],
    user: CurrentUser,
    session: DbSession,
) -> RestaurantSummary:
    """Return allowlisted metadata and aggregates from the protected menu.

    Zero matching dishes is a valid result. A restaurant detail view is not a
    recommendation or an authorization to place an order.
    """
    with _discovery_errors():
        location = resolve_catalog_location(
            session,
            user_id=user.id,
            city=params.city,
            address_id=params.address_id,
        )
        restaurant = get_restaurant_record(session, restaurant_id=restaurant_id)
        if restaurant is None:
            raise RestaurantNotFoundError()
        if restaurant.city != location.city:
            raise RestaurantCityMismatchError()

        now = current_utc_time()
        items: list[DishSummary] = []
        offset = 0
        total: int | None = None
        availability = None

        # Reuse the protected service rather than reading unfiltered dish rows.
        # Fixed time and deterministic ID tie-breaking keep page ordering stable.
        while True:
            menu = get_menu_for_user(
                session,
                user_id=user.id,
                restaurant_id=restaurant_id,
                query=MenuQuery(limit=100, offset=offset, sort_by="rating"),
                customer_location=location,
                now=now,
            )
            if menu.pagination.offset != offset:
                raise DiscoverySafetyError("Unexpected menu page offset.")
            if total is None:
                total = menu.pagination.total
                availability = menu.availability
            elif total != menu.pagination.total or availability != menu.availability:
                raise DiscoverySafetyError("Menu changed during detail verification.")
            items.extend(menu.items)
            if not menu.pagination.has_more:
                break
            if not menu.items:
                raise DiscoverySafetyError("Invalid menu pagination.")
            offset += menu.pagination.limit
            if offset > 10_000:
                raise DiscoverySafetyError("Menu pagination limit exceeded.")

        if len(items) != total:
            raise DiscoverySafetyError("Incomplete menu verification.")
        if len({item.id for item in items}) != len(items):
            raise DiscoverySafetyError("Duplicate menu items.")

        estimates = [
            item.delivery_estimate
            for item in items
            if item.delivery_estimate is not None
        ]

        return RestaurantSummary(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            cuisine=restaurant.cuisine,
            rating=restaurant.rating,
            price_band=restaurant.price_band,
            open_hours=restaurant.open_hours,
            availability=menu.availability,
            matching_dish_count=len(items),
            min_matching_price_paise=min(
                (item.price_paise for item in items), default=None
            ),
            delivery_estimate=min(
                estimates, key=lambda estimate: estimate.eta_minutes, default=None
            ),
        )
