"""Read-only catalog queries for restaurant and menu discovery."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.models.allergen import DishAllergen
from backend.app.models.dish import Dish
from backend.app.models.restaurant import Restaurant
from backend.app.schemas.catalog import (
    FoodFilters,
    RestaurantSearchQuery,
)
from backend.app.services.geospatial import normalize_city


@dataclass(frozen=True, slots=True)
class RestaurantRecord:
    """Allowlisted restaurant candidate."""

    id: str
    name: str
    city: str
    cuisine: str
    latitude: float
    longitude: float
    rating: Decimal
    open_hours: str
    is_open: bool
    price_band: int


@dataclass(frozen=True, slots=True)
class DishRecord:
    """Allowlisted menu candidate."""

    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    price_paise: int
    prep_minutes: int
    rating: Decimal
    allergen_metadata_status: str
    allergens: tuple[str, ...]


def restaurant_columns():
    """Select only fields required for discovery."""
    return (
        Restaurant.id,
        Restaurant.name,
        Restaurant.city,
        Restaurant.cuisine,
        Restaurant.latitude,
        Restaurant.longitude,
        Restaurant.rating,
        Restaurant.open_hours,
        Restaurant.is_open,
        Restaurant.price_band,
    )


def find_restaurant_candidates(
    session: Session,
    *,
    city: str,
    query: RestaurantSearchQuery,
) -> tuple[RestaurantRecord, ...]:
    """Retrieve restaurant candidates within a supported city."""

    normalized_city = normalize_city(city)

    statement = select(*restaurant_columns()).where(Restaurant.city == normalized_city)

    if query.city is not None:
        if query.city != normalized_city:
            raise ValueError("Conflicting search cities.")

    if query.cuisine is not None:
        statement = statement.where(
            func.lower(Restaurant.cuisine) == query.cuisine.lower()
        )

    if query.min_restaurant_rating is not None:
        statement = statement.where(Restaurant.rating >= query.min_restaurant_rating)

    if query.max_price_band is not None:
        statement = statement.where(Restaurant.price_band <= query.max_price_band)

    if query.open_only:
        statement = statement.where(Restaurant.is_open.is_(True))

    statement = statement.order_by(Restaurant.id)

    rows = session.execute(statement).mappings().all()

    return tuple(RestaurantRecord(**dict(row)) for row in rows)


def get_restaurant_record(
    session: Session,
    *,
    restaurant_id: str,
) -> RestaurantRecord | None:
    """Retrieve one restaurant without exposing internal fields."""

    statement = select(*restaurant_columns()).where(Restaurant.id == restaurant_id)

    row = session.execute(statement).mappings().one_or_none()

    if row is None:
        return None

    return RestaurantRecord(**dict(row))


def find_dish_candidates(
    session: Session,
    *,
    restaurant_ids: tuple[str, ...],
    filters: FoodFilters,
) -> tuple[DishRecord, ...]:
    """Retrieve dishes using parameterized database filters."""

    if not restaurant_ids:
        return ()

    statement = select(
        Dish.id,
        Dish.restaurant_id,
        Dish.name,
        Dish.veg_type,
        Dish.jain_friendly,
        Dish.spice_level,
        Dish.price_paise,
        Dish.prep_minutes,
        Dish.rating,
        Dish.allergen_metadata_status,
    ).where(Dish.restaurant_id.in_(restaurant_ids))

    if filters.diet == "veg":
        statement = statement.where(Dish.veg_type == "veg")

    elif filters.diet == "jain":
        statement = statement.where(
            Dish.veg_type == "veg",
            Dish.jain_friendly.is_(True),
        )

    elif filters.diet == "eggetarian":
        statement = statement.where(Dish.veg_type.in_(("veg", "egg")))

    if filters.exclude_allergens:
        excluded_dishes = select(DishAllergen.dish_id).where(
            DishAllergen.allergen_id.in_(filters.exclude_allergens)
        )

        statement = statement.where(
            Dish.allergen_metadata_status == "known",
            ~Dish.id.in_(excluded_dishes),
        )

    if filters.min_price_paise is not None:
        statement = statement.where(Dish.price_paise >= filters.min_price_paise)

    if filters.max_price_paise is not None:
        statement = statement.where(Dish.price_paise <= filters.max_price_paise)

    if filters.min_spice_level is not None:
        statement = statement.where(Dish.spice_level >= filters.min_spice_level)

    if filters.max_spice_level is not None:
        statement = statement.where(Dish.spice_level <= filters.max_spice_level)

    if filters.min_dish_rating is not None:
        statement = statement.where(Dish.rating >= filters.min_dish_rating)

    if filters.max_prep_minutes is not None:
        statement = statement.where(Dish.prep_minutes <= filters.max_prep_minutes)

    statement = statement.order_by(Dish.id)

    rows = session.execute(statement).mappings().all()

    if not rows:
        return ()

    dish_ids = tuple(row["id"] for row in rows)

    allergen_statement = (
        select(
            DishAllergen.dish_id,
            DishAllergen.allergen_id,
        )
        .where(DishAllergen.dish_id.in_(dish_ids))
        .order_by(
            DishAllergen.dish_id,
            DishAllergen.allergen_id,
        )
    )

    allergens_by_dish: dict[str, list[str]] = {dish_id: [] for dish_id in dish_ids}

    for dish_id, allergen_id in session.execute(allergen_statement):
        allergens_by_dish[dish_id].append(allergen_id)

    return tuple(
        DishRecord(
            **dict(row),
            allergens=tuple(allergens_by_dish[row["id"]]),
        )
        for row in rows
    )
