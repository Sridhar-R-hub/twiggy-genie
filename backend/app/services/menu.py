"""Deterministic restaurant menu retrieval and filtering."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from backend.app.schemas.catalog import (
    Coordinates,
    DeliveryEstimate,
    DishSummary,
    MenuQuery,
    MenuResponse,
    PageMetadata,
    RankingExplanation,
)
from backend.app.services.availability import (
    current_utc_time,
    evaluate_restaurant_availability,
)
from backend.app.services.catalog_repository import (
    find_dish_candidates,
    get_restaurant_record,
)
from backend.app.services.geospatial import (
    DEFAULT_DELIVERY_POLICY,
    DeliveryPolicy,
    ResolvedLocation,
    estimate_travel_minutes,
    haversine_distance_km,
)
from backend.app.services.ranking import (
    RankingMode,
    rank_dish,
    select_ranking_mode,
)


class RestaurantNotFoundError(LookupError):
    """Requested restaurant does not exist."""


class RestaurantCityMismatchError(ValueError):
    """Restaurant is outside the selected delivery city."""


def matches_menu_text(
    dish_name: str,
    query: str | None,
) -> bool:
    """Match literal search terms against the dish name."""
    if query is None:
        return True

    searchable_name = dish_name.casefold()

    return all(term in searchable_name for term in query.casefold().split())


def dish_recommendation_score(
    dish: DishSummary,
    *,
    mode: RankingMode | str = RankingMode.LEGACY,
) -> Decimal:
    """Return the normalized score; legacy mode preserves the original formula."""
    return rank_dish(dish, mode=mode).total_score


def sort_menu_items(
    items: list[DishSummary],
    sort_by: str,
    *,
    mode: RankingMode | str = RankingMode.LEGACY,
) -> list[DishSummary]:
    """Sort menu items with stable tie-breaking."""
    if sort_by != "recommended":
        items = [
            item.model_copy(update={"ranking": None})
            if item.ranking is not None
            else item
            for item in items
        ]

    if sort_by == "rating":
        return sorted(
            items,
            key=lambda item: (
                -item.rating,
                item.id,
            ),
        )

    if sort_by == "price_asc":
        return sorted(
            items,
            key=lambda item: (
                item.price_paise,
                -item.rating,
                item.id,
            ),
        )

    if sort_by == "price_desc":
        return sorted(
            items,
            key=lambda item: (
                -item.price_paise,
                -item.rating,
                item.id,
            ),
        )

    if sort_by == "prep_time":
        return sorted(
            items,
            key=lambda item: (
                item.prep_minutes,
                item.price_paise,
                item.id,
            ),
        )

    if sort_by == "recommended":
        ranked = [(item, rank_dish(item, mode=mode)) for item in items]
        ranked.sort(
            key=lambda pair: (
                -pair[1].total_score,
                -pair[0].rating,
                pair[0].id,
            ),
        )
        return [
            item.model_copy(
                update={"ranking": RankingExplanation.model_validate(result)}
            )
            for item, result in ranked
        ]

    raise ValueError("Unsupported menu sorting method.")


def get_menu(
    session: Session,
    *,
    restaurant_id: str,
    query: MenuQuery,
    customer_location: ResolvedLocation,
    now: datetime | None = None,
    policy: DeliveryPolicy = DEFAULT_DELIVERY_POLICY,
) -> MenuResponse:
    """Retrieve a filtered menu for one restaurant.

    The caller must enforce authenticated user preferences
    and delivery address ownership before calling this service.

    Closed restaurants may be browsed but cannot accept orders.
    """
    query = MenuQuery.model_validate(query.model_dump())

    restaurant = get_restaurant_record(
        session,
        restaurant_id=restaurant_id,
    )

    if restaurant is None:
        raise RestaurantNotFoundError("Restaurant not found.")

    if restaurant.city != customer_location.city:
        raise RestaurantCityMismatchError("Restaurant is outside the delivery city.")

    timestamp = current_utc_time() if now is None else now

    availability = evaluate_restaurant_availability(
        is_open=restaurant.is_open,
        open_hours=restaurant.open_hours,
        now=timestamp,
    )

    restaurant_coordinates = Coordinates(
        latitude=restaurant.latitude,
        longitude=restaurant.longitude,
    )

    distance = haversine_distance_km(
        restaurant_coordinates,
        customer_location.coordinates,
    )

    travel_minutes = estimate_travel_minutes(
        distance,
        policy=policy,
    )

    candidates = find_dish_candidates(
        session,
        restaurant_ids=(restaurant.id,),
        filters=query,
    )

    items: list[DishSummary] = []

    for dish in candidates:
        if dish.restaurant_id != restaurant.id:
            raise ValueError("Unexpected dish restaurant identifier.")

        if not matches_menu_text(
            dish.name,
            query.query,
        ):
            continue

        eta_minutes = dish.prep_minutes + travel_minutes

        if query.max_eta_minutes is not None and eta_minutes > query.max_eta_minutes:
            continue

        estimate = DeliveryEstimate(
            distance_km=distance,
            travel_minutes=travel_minutes,
            prep_minutes=dish.prep_minutes,
            eta_minutes=eta_minutes,
            location_source=customer_location.source,
        )

        items.append(
            DishSummary(
                id=dish.id,
                restaurant_id=dish.restaurant_id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                price_paise=dish.price_paise,
                prep_minutes=dish.prep_minutes,
                rating=dish.rating,
                allergens=list(dish.allergens),
                allergen_metadata_status=(dish.allergen_metadata_status),
                delivery_estimate=estimate,
            )
        )

    # Resolve strategy from effective constraints only after filtering.
    ranking_mode = select_ranking_mode(
        requested_mode=None if query.ranking_mode == "auto" else query.ranking_mode,
        max_price_paise=query.max_price_paise,
        max_eta_minutes=query.max_eta_minutes,
    )
    sorted_items = sort_menu_items(
        items,
        query.sort_by,
        mode=ranking_mode,
    )

    total = len(sorted_items)

    page = sorted_items[query.offset : query.offset + query.limit]

    return MenuResponse(
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        availability=availability,
        items=page,
        pagination=PageMetadata(
            total=total,
            limit=query.limit,
            offset=query.offset,
            has_more=(query.offset + query.limit < total),
        ),
    )
