"""Verify SmartRank against the isolated authentication PostgreSQL catalog.

Uses the existing authentication-test endpoint guard and catalog fingerprint.
Discovery runs in a PostgreSQL read-only transaction. No user is created.
"""

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import text

from backend.app.core.config import Settings
from backend.app.db.session import DatabaseManager
from backend.app.guardrails.food_safety import (
    SafetyPreferences,
    enforce_food_filters,
    evaluate_food_safety,
)
from backend.app.schemas.catalog import (
    MenuQuery,
    RankingExplanation,
    RestaurantSearchQuery,
)
from backend.app.services.geospatial import resolve_delivery_location
from backend.app.services.menu import get_menu
from backend.app.services.ranking import (
    RankingMode,
    rank_dish,
    rank_restaurant,
)
from backend.app.services.restaurant_search import search_restaurants
from backend.scripts.migrate_auth_test import catalog_fingerprint, current_revision
from backend.scripts.verify_auth_database import (
    AUTH_COMPATIBLE_REVISIONS,
    get_test_database_url,
    verify_database,
)

CITIES = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")
STRATEGIES = ("auto", *(mode.value for mode in RankingMode))

# A fixed local timestamp makes availability and repeated requests comparable.
NOW = datetime(2026, 12, 23, 19, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
STORED = SafetyPreferences(diet="veg", allergens=frozenset({"peanut"}))
EXPECTED_ALLERGENS = {"gluten", "peanut"}

AUTO_CONSTRAINTS = (
    ("budget", {"max_price_paise": 20000}),
    ("express", {"max_eta_minutes": 30}),
    ("balanced", {"max_price_paise": 20000, "max_eta_minutes": 30}),
)


class VerificationError(RuntimeError):
    """A verification invariant failed."""


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def effective_query(query_type, strategy, **constraints):
    """Merge the stored Guardian restrictions with an attempted looser request."""
    requested = query_type(
        ranking_mode=strategy,
        diet="nonveg",
        exclude_allergens=["gluten"],
        limit=100,
        **constraints,
    )
    effective = enforce_food_filters(requested, stored=STORED)

    require(type(effective) is query_type, "Guardian changed the query type.")
    require(effective.diet == "veg", "Stored vegetarian preference was weakened.")
    require(
        set(effective.exclude_allergens) == EXPECTED_ALLERGENS,
        "Stored allergen restrictions were lost.",
    )
    require(effective.ranking_mode == strategy, "Guardian changed ranking strategy.")
    for name, value in constraints.items():
        require(getattr(effective, name) == value, f"Constraint lost: {name}.")
    return effective


def verify_complete_page(response):
    items = response.items
    ids = [item.id for item in items]
    require(
        len(ids) == response.pagination.total and not response.pagination.has_more,
        "Verification requires a complete page; catalog exceeded the page limit.",
    )
    require(len(ids) == len(set(ids)), "Result contains duplicate catalog IDs.")
    return ids


def verify_explanation(item, expected):
    actual = item.ranking
    require(actual is not None, f"Missing ranking: {item.id}.")
    reference = RankingExplanation.model_validate(expected)

    require(
        actual.model_dump(exclude={"reasons"})
        == reference.model_dump(exclude={"reasons"}),
        f"Ranking breakdown differs from SmartRank: {item.id}.",
    )
    require(
        actual.reasons[: len(reference.reasons)] == reference.reasons,
        f"Ranking explanation differs from SmartRank: {item.id}.",
    )
    require(
        Decimal("0") <= actual.score_out_of_100 <= Decimal("100"),
        f"Invalid ranking score: {item.id}.",
    )


def verify_restaurants(response, query, city, mode):
    ids = verify_complete_page(response)
    keys = []

    for item in response.items:
        require(item.city == city, f"Cross-city restaurant: {item.id}.")
        require(item.matching_dish_count > 0, f"No matching dishes: {item.id}.")
        require(item.min_matching_price_paise is not None, "Missing catalog price.")
        require(item.delivery_estimate is not None, "Missing estimated delivery.")
        if query.open_only:
            require(item.availability.is_open, f"Closed restaurant: {item.id}.")
        if query.max_price_paise is not None:
            require(
                item.min_matching_price_paise <= query.max_price_paise,
                f"Restaurant price exceeds requested budget: {item.id}.",
            )
        if query.max_eta_minutes is not None:
            require(
                item.delivery_estimate.eta_minutes <= query.max_eta_minutes,
                f"Restaurant ETA exceeds requested maximum: {item.id}.",
            )

        expected = rank_restaurant(item, mode=mode)
        verify_explanation(item, expected)
        keys.append(
            (
                not item.availability.is_open,
                -expected.total_score,
                -item.rating,
                item.id,
            )
        )

    require(keys == sorted(keys), "Restaurant ranking order is incorrect.")
    return ids


def verify_menu(response, query, restaurant, mode):
    ids = verify_complete_page(response)
    require(response.restaurant_id == restaurant.id, "Wrong restaurant menu.")

    safety = SafetyPreferences(
        diet=query.diet,
        allergens=frozenset(query.exclude_allergens),
    )
    keys = []

    for item in response.items:
        require(item.restaurant_id == restaurant.id, "Cross-restaurant menu item.")
        decision = evaluate_food_safety(
            preferences=safety,
            veg_type=item.veg_type,
            jain_friendly=item.jain_friendly,
            allergens=item.allergens,
            allergen_metadata_status=item.allergen_metadata_status,
        )
        require(decision.allowed, f"Guardian rejected menu dish: {item.id}.")
        require(item.delivery_estimate is not None, "Missing dish ETA.")
        if query.max_price_paise is not None:
            require(
                item.price_paise <= query.max_price_paise,
                f"Dish exceeds budget: {item.id}.",
            )
        if query.max_eta_minutes is not None:
            require(
                item.delivery_estimate.eta_minutes <= query.max_eta_minutes,
                f"Dish exceeds ETA: {item.id}.",
            )

        expected = rank_dish(item, mode=mode)
        verify_explanation(item, expected)
        keys.append((-expected.total_score, -item.rating, item.id))

    require(keys == sorted(keys), "Menu ranking order is incorrect.")
    require(
        len(ids) == restaurant.matching_dish_count,
        "Restaurant count differs from its equivalently filtered menu.",
    )
    require(bool(ids), "Restaurant advertised matches but menu is empty.")
    require(
        min(item.price_paise for item in response.items)
        == restaurant.min_matching_price_paise,
        "Restaurant minimum price differs from menu.",
    )
    require(
        min(item.delivery_estimate.eta_minutes for item in response.items)
        == restaurant.delivery_estimate.eta_minutes,
        "Restaurant fastest ETA differs from menu.",
    )
    return ids


def verify_city(session, city):
    location = resolve_delivery_location(city=city)
    restaurant_orders = {}
    menu_orders = {}
    baseline_restaurants = None
    baseline_menu = None
    sample = None

    print(f"\n--- {city} ---")
    for strategy in STRATEGIES:
        selected = "balanced" if strategy == "auto" else strategy
        restaurant_query = effective_query(
            RestaurantSearchQuery,
            strategy,
            city=city,
            open_only=False,
        )
        result = search_restaurants(
            session,
            query=restaurant_query,
            customer_location=location,
            now=NOW,
        )
        ids = verify_restaurants(result, restaurant_query, city, selected)
        require(bool(ids), f"No eligible restaurant in {city}.")

        if baseline_restaurants is None:
            baseline_restaurants = result
            sample = result.items[0]

            repeated = search_restaurants(
                session,
                query=restaurant_query,
                customer_location=location,
                now=NOW,
            )
            require(repeated == result, f"Nondeterministic search in {city}.")
        else:
            require(
                set(ids) == {item.id for item in baseline_restaurants.items},
                "Changing ranking altered eligible restaurant membership.",
            )
            if strategy == "balanced":
                require(result == baseline_restaurants, "Auto differs from balanced.")

        menu_query = effective_query(MenuQuery, strategy)
        menu_result = get_menu(
            session,
            restaurant_id=sample.id,
            query=menu_query,
            customer_location=location,
            now=NOW,
        )
        menu_ids = verify_menu(menu_result, menu_query, sample, selected)

        if baseline_menu is None:
            baseline_menu = menu_result
            repeated_menu = get_menu(
                session,
                restaurant_id=sample.id,
                query=menu_query,
                customer_location=location,
                now=NOW,
            )
            require(repeated_menu == menu_result, f"Nondeterministic menu in {city}.")
        else:
            require(
                set(menu_ids) == {item.id for item in baseline_menu.items},
                "Changing ranking altered eligible dish membership.",
            )
            if strategy == "balanced":
                require(
                    menu_result == baseline_menu, "Auto menu differs from balanced."
                )

        restaurant_orders[strategy] = tuple(ids)
        menu_orders[strategy] = tuple(menu_ids)

        top = result.items[0]
        top_dish = menu_result.items[0]
        print(
            f"[PASS] {strategy:8} | restaurants: {len(ids):2} "
            f"| top: {top.id} {top.ranking.score_out_of_100} "
            f"| sample menu: {sample.id} ({len(menu_ids)} dishes) "
            f"| top dish: {top_dish.id} {top_dish.ranking.score_out_of_100}"
        )

    # Check automatic strategy selection and hard constraints on real data.
    # Empty constrained results are valid; do not manufacture recommendations.
    for selected, constraints in AUTO_CONSTRAINTS:
        restaurant_query = effective_query(
            RestaurantSearchQuery,
            "auto",
            city=city,
            open_only=False,
            **constraints,
        )
        result = search_restaurants(
            session,
            query=restaurant_query,
            customer_location=location,
            now=NOW,
        )
        ids = verify_restaurants(result, restaurant_query, city, selected)

        if result.items:
            constrained_restaurant = result.items[0]
            menu_query = effective_query(MenuQuery, "auto", **constraints)
            menu_result = get_menu(
                session,
                restaurant_id=constrained_restaurant.id,
                query=menu_query,
                customer_location=location,
                now=NOW,
            )
            verify_menu(menu_result, menu_query, constrained_restaurant, selected)

        print(f"[PASS] Auto -> {selected} | {constraints} | matches: {len(ids)}")

    restaurant_changed = len(set(restaurant_orders.values())) > 1
    menu_changed = len(set(menu_orders.values())) > 1
    print(f"Restaurant order changed by strategy: {restaurant_changed}")
    print(f"Sample menu order changed by strategy: {menu_changed}")

    return restaurant_changed, menu_changed


def main():
    print("=== LIVE SMARTRANK VERIFICATION ===")
    print("Target: approved isolated authentication test branch")
    print("Mode: READ ONLY")
    print("No migration, user creation, or catalog ingestion will be performed.")
    print(f"Fixed evaluation time: {NOW.isoformat()}")

    database = None
    try:
        database_url = get_test_database_url()
        verify_database()
        require(
            current_revision(database_url) in AUTH_COMPATIBLE_REVISIONS,
            "Authentication test schema is not at the approved revision.",
        )
        fingerprint_before = catalog_fingerprint(database_url)
        settings = Settings(
            _env_file=None,
            app_env="testing",
            database_url=database_url,
            database_pool_size=1,
            database_max_overflow=0,
            database_connect_timeout=15,
        )
        database = DatabaseManager(settings)

        with database.session() as session:
            # Must be the first statement in the discovery transaction.
            session.execute(text("SET TRANSACTION READ ONLY"))
            require(
                session.execute(text("SHOW transaction_read_only")).scalar_one()
                == "on",
                "PostgreSQL transaction is not read-only.",
            )
            print("[PASS] Read-only PostgreSQL transaction confirmed.")

            results = [verify_city(session, city) for city in CITIES]

        fingerprint_after = catalog_fingerprint(database_url)
        require(fingerprint_before == fingerprint_after, "Catalog fingerprint changed.")
        print("\n[PASS] Catalog fingerprint unchanged.")
        verify_database()

        print(f"[PASS] Cities verified: {len(results)}/{len(CITIES)}")
        print(
            "[INFO] Cities with mode-dependent restaurant ordering: "
            f"{sum(item[0] for item in results)}/{len(CITIES)}"
        )
        print(
            "[INFO] Cities with mode-dependent sample menu ordering: "
            f"{sum(item[1] for item in results)}/{len(CITIES)}"
        )
        print("[SUCCESS] Live SmartRank catalog verification completed.")
        return 0

    except VerificationError as exc:
        print(f"[FAILED] {exc}")
        return 1

    except Exception as exc:
        # Never print database credentials, connection strings, or SQL parameters.
        print(f"[FAILED] Verification stopped. Error type: {type(exc).__name__}")
        return 1

    finally:
        if database is not None:
            database.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
