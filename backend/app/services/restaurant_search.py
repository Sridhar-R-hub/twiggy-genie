"""Restaurant discovery using deterministic catalog constraints."""

from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from backend.app.schemas.catalog import (
    Coordinates,
    PageMetadata,
    RankingExplanation,
    RestaurantSearchQuery,
    RestaurantSearchResponse,
    RestaurantSummary,
)
from backend.app.services.availability import (
    current_utc_time,
    evaluate_restaurant_availability,
)
from backend.app.services.catalog_repository import (
    DishRecord,
    RestaurantRecord,
    find_dish_candidates,
    find_restaurant_candidates,
)
from backend.app.services.geospatial import (
    DEFAULT_DELIVERY_POLICY,
    DeliveryPolicy,
    ResolvedLocation,
    estimate_delivery,
    estimate_travel_minutes,
    haversine_distance_km,
    normalize_city,
)
from backend.app.services.ranking import (
    RankingMode,
    rank_restaurant,
    select_ranking_mode,
)


def matches_text(
    restaurant: RestaurantRecord,
    dish: DishRecord,
    query: str | None,
) -> bool:
    """Match literal search text against approved catalog fields."""
    if query is None:
        return True

    terms = query.casefold().split()

    searchable_text = " ".join(
        (
            restaurant.name,
            restaurant.cuisine,
            dish.name,
        )
    ).casefold()

    return all(term in searchable_text for term in terms)


def group_dishes(
    dishes: tuple[DishRecord, ...],
) -> dict[str, list[DishRecord]]:
    """Group candidate dishes by restaurant identifier."""
    grouped: dict[str, list[DishRecord]] = defaultdict(list)

    for dish in dishes:
        grouped[dish.restaurant_id].append(dish)

    return dict(grouped)


def recommendation_score(
    restaurant: RestaurantSummary,
    *,
    mode: RankingMode | str = RankingMode.LEGACY,
) -> Decimal:
    """Return the normalized score; legacy mode preserves the original formula."""
    return rank_restaurant(restaurant, mode=mode).total_score


def sort_restaurants(
    restaurants: list[RestaurantSummary],
    sort_by: str,
    *,
    mode: RankingMode | str = RankingMode.LEGACY,
) -> list[RestaurantSummary]:
    """Sort results with deterministic tie-breaking."""

    if sort_by != "recommended":
        restaurants = [
            item.model_copy(update={"ranking": None})
            if item.ranking is not None
            else item
            for item in restaurants
        ]

    def price_key(item: RestaurantSummary):
        return (
            item.min_matching_price_paise is None,
            item.min_matching_price_paise or 0,
            -item.rating,
            item.id,
        )

    def distance_key(item: RestaurantSummary):
        return (
            item.delivery_estimate is None,
            (
                item.delivery_estimate.distance_km
                if item.delivery_estimate
                else float("inf")
            ),
            -item.rating,
            item.id,
        )

    def eta_key(item: RestaurantSummary):
        return (
            item.delivery_estimate is None,
            (
                item.delivery_estimate.eta_minutes
                if item.delivery_estimate
                else float("inf")
            ),
            -item.rating,
            item.id,
        )

    if sort_by == "rating":
        return sorted(
            restaurants,
            key=lambda item: (
                -item.rating,
                item.id,
            ),
        )

    if sort_by == "price":
        return sorted(
            restaurants,
            key=price_key,
        )

    if sort_by == "distance":
        return sorted(
            restaurants,
            key=distance_key,
        )

    if sort_by == "eta":
        return sorted(
            restaurants,
            key=eta_key,
        )

    if sort_by == "recommended":
        ranked = [(item, rank_restaurant(item, mode=mode)) for item in restaurants]
        ranked.sort(
            key=lambda pair: (
                not pair[0].availability.is_open,
                -pair[1].total_score,
                -pair[0].rating,
                pair[0].id,
            ),
        )

        results = []
        for item, result in ranked:
            explanation = RankingExplanation.model_validate(result)
            if (
                item.min_matching_price_paise is not None
                and item.delivery_estimate is not None
            ):
                explanation = explanation.model_copy(
                    update={
                        "reasons": (
                            *explanation.reasons,
                            "Lowest matching price and fastest ETA may refer to "
                            "different dishes.",
                        )
                    },
                )
            results.append(item.model_copy(update={"ranking": explanation}))
        return results

    raise ValueError("Unsupported restaurant sorting method.")


def search_restaurants(
    session: Session,
    *,
    query: RestaurantSearchQuery,
    customer_location: ResolvedLocation,
    now: datetime | None = None,
    policy: DeliveryPolicy = DEFAULT_DELIVERY_POLICY,
) -> RestaurantSearchResponse:
    """Search restaurants using validated effective food filters.

    The caller must resolve authenticated user preferences,
    enforce address ownership, and merge dietary restrictions
    before invoking this internal service.
    """
    query = RestaurantSearchQuery.model_validate(query.model_dump())

    city = normalize_city(customer_location.city)

    if query.city is not None and query.city != city:
        raise ValueError("Search city and customer location disagree.")

    timestamp = current_utc_time() if now is None else now

    candidates = find_restaurant_candidates(
        session,
        city=city,
        query=query,
    )

    eligible_restaurants = []

    for restaurant in candidates:
        availability = evaluate_restaurant_availability(
            is_open=restaurant.is_open,
            open_hours=restaurant.open_hours,
            now=timestamp,
        )

        if query.open_only and not availability.is_open:
            continue

        coordinates = Coordinates(
            latitude=restaurant.latitude,
            longitude=restaurant.longitude,
        )

        distance = haversine_distance_km(
            coordinates,
            customer_location.coordinates,
        )

        if query.max_distance_km is not None and distance > query.max_distance_km:
            continue

        travel_minutes = estimate_travel_minutes(
            distance,
            policy=policy,
        )

        eligible_restaurants.append(
            (
                restaurant,
                availability,
                coordinates,
                travel_minutes,
            )
        )

    restaurant_ids = tuple(
        restaurant.id for restaurant, _, _, _ in eligible_restaurants
    )

    dishes = find_dish_candidates(
        session,
        restaurant_ids=restaurant_ids,
        filters=query,
    )

    dishes_by_restaurant = group_dishes(dishes)

    results: list[RestaurantSummary] = []

    for (
        restaurant,
        availability,
        coordinates,
        travel_minutes,
    ) in eligible_restaurants:
        matching_dishes = []

        for dish in dishes_by_restaurant.get(
            restaurant.id,
            [],
        ):
            if not matches_text(
                restaurant,
                dish,
                query.query,
            ):
                continue

            eta = dish.prep_minutes + travel_minutes

            if query.max_eta_minutes is not None and eta > query.max_eta_minutes:
                continue

            matching_dishes.append(dish)

        if not matching_dishes:
            continue

        cheapest_price = min(dish.price_paise for dish in matching_dishes)

        fastest_dish = min(
            matching_dishes,
            key=lambda dish: (
                dish.prep_minutes,
                dish.price_paise,
                dish.id,
            ),
        )

        delivery_estimate = estimate_delivery(
            restaurant_coordinates=coordinates,
            customer_location=customer_location,
            prep_minutes=fastest_dish.prep_minutes,
            policy=policy,
        )

        results.append(
            RestaurantSummary(
                id=restaurant.id,
                name=restaurant.name,
                city=restaurant.city,
                cuisine=restaurant.cuisine,
                rating=restaurant.rating,
                price_band=restaurant.price_band,
                open_hours=restaurant.open_hours,
                availability=availability,
                matching_dish_count=len(matching_dishes),
                min_matching_price_paise=cheapest_price,
                delivery_estimate=delivery_estimate,
            )
        )

    # Resolve strategy from effective constraints only after filtering.
    ranking_mode = select_ranking_mode(
        requested_mode=None if query.ranking_mode == "auto" else query.ranking_mode,
        max_price_paise=query.max_price_paise,
        max_eta_minutes=query.max_eta_minutes,
    )
    sorted_results = sort_restaurants(
        results,
        query.sort_by,
        mode=ranking_mode,
    )

    total = len(sorted_results)

    page = sorted_results[query.offset : query.offset + query.limit]

    return RestaurantSearchResponse(
        items=page,
        pagination=PageMetadata(
            total=total,
            limit=query.limit,
            offset=query.offset,
            has_more=(query.offset + query.limit < total),
        ),
    )
