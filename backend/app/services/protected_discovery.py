"""Authenticated restaurant and menu discovery with Guardian."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.guardrails.food_safety import (
    SafetyPreferences,
    enforce_food_filters,
    evaluate_food_safety,
)
from backend.app.schemas.catalog import (
    MenuQuery,
    MenuResponse,
    RestaurantSearchQuery,
    RestaurantSearchResponse,
)
from backend.app.services.geospatial import (
    DEFAULT_DELIVERY_POLICY,
    DeliveryPolicy,
    ResolvedLocation,
)
from backend.app.services.menu import get_menu
from backend.app.services.restaurant_search import (
    search_restaurants,
)
from backend.app.services.user_preferences import (
    load_user_preferences,
)


class DiscoverySafetyError(RuntimeError):
    """A discovery result failed independent safety validation."""


def search_restaurants_for_user(
    session: Session,
    *,
    user_id: UUID,
    query: RestaurantSearchQuery,
    customer_location: ResolvedLocation,
    now: datetime | None = None,
    policy: DeliveryPolicy = DEFAULT_DELIVERY_POLICY,
) -> RestaurantSearchResponse:
    """Search restaurants using authenticated safety preferences.

    The caller must verify the user's identity and resolve
    an authorized delivery location.
    """

    preferences = load_user_preferences(
        session,
        user_id=user_id,
    )

    effective_query = enforce_food_filters(
        query,
        stored=preferences.safety,
    )

    return search_restaurants(
        session,
        query=effective_query,
        customer_location=customer_location,
        now=now,
        policy=policy,
    )


def get_menu_for_user(
    session: Session,
    *,
    user_id: UUID,
    restaurant_id: str,
    query: MenuQuery,
    customer_location: ResolvedLocation,
    now: datetime | None = None,
    policy: DeliveryPolicy = DEFAULT_DELIVERY_POLICY,
) -> MenuResponse:
    """Retrieve a menu with enforced user safety restrictions."""

    preferences = load_user_preferences(
        session,
        user_id=user_id,
    )

    effective_query = enforce_food_filters(
        query,
        stored=preferences.safety,
    )

    result = get_menu(
        session,
        restaurant_id=restaurant_id,
        query=effective_query,
        customer_location=customer_location,
        now=now,
        policy=policy,
    )

    effective_safety = SafetyPreferences(
        diet=effective_query.diet,
        allergens=frozenset(effective_query.exclude_allergens),
    )

    # Independent defense-in-depth verification.
    # Do not return a menu that violates effective restrictions.
    for dish in result.items:
        decision = evaluate_food_safety(
            preferences=effective_safety,
            veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            allergens=dish.allergens,
            allergen_metadata_status=(dish.allergen_metadata_status),
        )

        if not decision.allowed:
            raise DiscoverySafetyError("Menu failed safety verification.")

    return result
