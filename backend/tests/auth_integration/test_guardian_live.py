"""Live PostgreSQL tests for Genie Guardian discovery."""

from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from backend.app.guardrails.food_safety import (
    SafetyPreferences,
    evaluate_food_safety,
)
from backend.app.models import (
    Profile,
    ProfileAllergen,
    User,
)
from backend.app.schemas.catalog import (
    MenuQuery,
    RestaurantSearchQuery,
)
from backend.app.security.passwords import hash_password
from backend.app.services.catalog_repository import (
    find_dish_candidates,
    find_restaurant_candidates,
)
from backend.app.services.geospatial import (
    resolve_delivery_location,
)
from backend.app.services.protected_discovery import (
    get_menu_for_user,
    search_restaurants_for_user,
)
from backend.app.services.user_preferences import (
    UserPreferencesNotFoundError,
    load_user_preferences,
)

TIMESTAMP = datetime(
    2026,
    12,
    23,
    19,
    0,
    tzinfo=ZoneInfo("Asia/Kolkata"),
)

LOCATION = resolve_delivery_location(city="Bengaluru")


@pytest.fixture
def guardian_context(auth_test_database):
    """Create isolated synthetic users in a rollback transaction."""

    with auth_test_database.session() as session:
        try:
            user_a = User(
                id=uuid4(),
                email=f"guardian-a-{uuid4().hex}@example.com",
                password_hash=hash_password("Synthetic-Test-Password-123!"),
                is_active=True,
                is_evaluation=True,
            )

            user_b = User(
                id=uuid4(),
                email=f"guardian-b-{uuid4().hex}@example.com",
                password_hash=hash_password("Synthetic-Test-Password-456!"),
                is_active=True,
                is_evaluation=True,
            )

            session.add_all([user_a, user_b])
            session.flush()

            session.add_all(
                [
                    Profile(
                        user_id=user_a.id,
                        diet="veg",
                        city="Bengaluru",
                        default_budget_paise=30000,
                    ),
                    Profile(
                        user_id=user_b.id,
                        diet="nonveg",
                        city="Bengaluru",
                        default_budget_paise=50000,
                    ),
                ]
            )

            session.flush()

            session.add_all(
                [
                    ProfileAllergen(
                        user_id=user_a.id,
                        allergen_id="peanut",
                    ),
                    ProfileAllergen(
                        user_id=user_b.id,
                        allergen_id="shellfish",
                    ),
                ]
            )

            session.flush()

            yield session, user_a.id, user_b.id

        finally:
            session.rollback()


def get_city_restaurants(session):
    return find_restaurant_candidates(
        session,
        city="Bengaluru",
        query=RestaurantSearchQuery(open_only=False),
    )


def collect_user_menu(
    session,
    user_id,
    query=None,
):
    """Collect all matching dishes across the city."""

    items = []

    for restaurant in get_city_restaurants(session):
        result = get_menu_for_user(
            session,
            user_id=user_id,
            restaurant_id=restaurant.id,
            query=(query if query is not None else MenuQuery(limit=100)),
            customer_location=LOCATION,
            now=TIMESTAMP,
        )

        items.extend(result.items)

    return items


def assert_safe_dishes(
    items,
    preferences,
):
    """Verify every returned dish independently."""

    assert items, "Expected nonempty matching dishes."

    for dish in items:
        decision = evaluate_food_safety(
            preferences=preferences,
            veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            allergens=dish.allergens,
            allergen_metadata_status=(dish.allergen_metadata_status),
        )

        assert decision.allowed, f"Unsafe dish {dish.id}: {decision.codes}"


def test_live_profile_isolation(guardian_context):
    session, user_a, user_b = guardian_context

    preferences_a = load_user_preferences(
        session,
        user_id=user_a,
    )

    preferences_b = load_user_preferences(
        session,
        user_id=user_b,
    )

    assert preferences_a.user_id == user_a
    assert preferences_b.user_id == user_b

    assert preferences_a.safety.diet == "veg"
    assert preferences_b.safety.diet == "nonveg"

    assert preferences_a.safety.allergens == (frozenset({"peanut"}))

    assert preferences_b.safety.allergens == (frozenset({"shellfish"}))

    assert preferences_a.default_budget_paise == 30000
    assert preferences_b.default_budget_paise == 50000


def test_live_missing_user_rejected(guardian_context):
    session, _, _ = guardian_context

    with pytest.raises(UserPreferencesNotFoundError):
        load_user_preferences(
            session,
            user_id=uuid4(),
        )


def test_live_inactive_user_rejected(guardian_context):
    session, user_a, _ = guardian_context

    user = session.get(User, user_a)

    user.is_active = False

    session.flush()

    with pytest.raises(UserPreferencesNotFoundError):
        load_user_preferences(
            session,
            user_id=user_a,
        )


def test_live_profile_without_allergens(
    guardian_context,
):
    session, user_a, _ = guardian_context

    association = session.get(
        ProfileAllergen,
        (user_a, "peanut"),
    )

    session.delete(association)
    session.flush()

    preferences = load_user_preferences(
        session,
        user_id=user_a,
    )

    assert preferences.safety.diet == "veg"
    assert preferences.safety.allergens == frozenset()


def test_live_preference_update_visible(
    guardian_context,
):
    session, user_a, _ = guardian_context

    before = load_user_preferences(
        session,
        user_id=user_a,
    )

    assert before.safety.diet == "veg"

    profile = session.get(Profile, user_a)

    profile.diet = "jain"

    session.add(
        ProfileAllergen(
            user_id=user_a,
            allergen_id="gluten",
        )
    )

    session.flush()

    after = load_user_preferences(
        session,
        user_id=user_a,
    )

    assert after.safety.diet == "jain"

    assert after.safety.allergens == frozenset({"peanut", "gluten"})


def test_live_vegetarian_menu_enforcement(
    guardian_context,
):
    session, user_a, _ = guardian_context

    items = collect_user_menu(
        session,
        user_a,
    )

    assert_safe_dishes(
        items,
        SafetyPreferences(
            diet="veg",
            allergens=frozenset({"peanut"}),
        ),
    )

    assert all(dish.veg_type == "veg" for dish in items)

    assert all("peanut" not in dish.allergens for dish in items)


def test_live_nonvegetarian_menu_enforcement(
    guardian_context,
):
    session, _, user_b = guardian_context

    items = collect_user_menu(
        session,
        user_b,
    )

    assert_safe_dishes(
        items,
        SafetyPreferences(
            diet="nonveg",
            allergens=frozenset({"shellfish"}),
        ),
    )

    assert any(dish.veg_type == "nonveg" for dish in items)


def test_live_diet_override_prevented(
    guardian_context,
):
    session, user_a, _ = guardian_context

    items = collect_user_menu(
        session,
        user_a,
        MenuQuery(
            diet="nonveg",
            limit=100,
        ),
    )

    assert_safe_dishes(
        items,
        SafetyPreferences(
            diet="veg",
            allergens=frozenset({"peanut"}),
        ),
    )


def test_live_additional_allergen_enforced(
    guardian_context,
):
    session, user_a, _ = guardian_context

    items = collect_user_menu(
        session,
        user_a,
        MenuQuery(
            exclude_allergens=["gluten"],
            limit=100,
        ),
    )

    assert_safe_dishes(
        items,
        SafetyPreferences(
            diet="veg",
            allergens=frozenset({"peanut", "gluten"}),
        ),
    )


def test_live_stricter_jain_request(
    guardian_context,
):
    session, user_a, _ = guardian_context

    items = collect_user_menu(
        session,
        user_a,
        MenuQuery(
            diet="jain",
            limit=100,
        ),
    )

    assert_safe_dishes(
        items,
        SafetyPreferences(
            diet="jain",
            allergens=frozenset({"peanut"}),
        ),
    )

    assert all(dish.veg_type == "veg" and dish.jain_friendly for dish in items)


def test_live_menu_results_differ_by_user(
    guardian_context,
):
    session, user_a, user_b = guardian_context

    items_a = collect_user_menu(
        session,
        user_a,
    )

    items_b = collect_user_menu(
        session,
        user_b,
    )

    ids_a = {dish.id for dish in items_a}

    ids_b = {dish.id for dish in items_b}

    assert ids_a
    assert ids_b
    assert ids_a != ids_b

    assert any(dish.veg_type == "nonveg" and dish.id not in ids_a for dish in items_b)


def test_live_price_constraint(
    guardian_context,
):
    session, user_a, _ = guardian_context

    items = collect_user_menu(
        session,
        user_a,
        MenuQuery(
            max_price_paise=20000,
            limit=100,
        ),
    )

    assert_safe_dishes(
        items,
        SafetyPreferences(
            diet="veg",
            allergens=frozenset({"peanut"}),
        ),
    )

    assert all(dish.price_paise <= 20000 for dish in items)


def test_live_search_matches_protected_menus(
    guardian_context,
):
    session, user_a, _ = guardian_context

    result = search_restaurants_for_user(
        session,
        user_id=user_a,
        query=RestaurantSearchQuery(
            open_only=False,
            diet="nonveg",
            exclude_allergens=["gluten"],
            limit=100,
        ),
        customer_location=LOCATION,
        now=TIMESTAMP,
    )

    assert result.items

    expected_preferences = SafetyPreferences(
        diet="veg",
        allergens=frozenset({"peanut", "gluten"}),
    )

    for restaurant in result.items:
        menu = get_menu_for_user(
            session,
            user_id=user_a,
            restaurant_id=restaurant.id,
            query=MenuQuery(
                exclude_allergens=["gluten"],
                limit=100,
            ),
            customer_location=LOCATION,
            now=TIMESTAMP,
        )

        assert_safe_dishes(
            menu.items,
            expected_preferences,
        )

        assert restaurant.matching_dish_count == menu.pagination.total

        assert restaurant.min_matching_price_paise == min(
            dish.price_paise for dish in menu.items
        )


def test_live_repository_filtering(
    guardian_context,
):
    session, _, _ = guardian_context

    restaurants = get_city_restaurants(session)

    items = find_dish_candidates(
        session,
        restaurant_ids=tuple(restaurant.id for restaurant in restaurants),
        filters=MenuQuery(
            diet="jain",
            exclude_allergens=[
                "peanut",
                "gluten",
            ],
        ),
    )

    assert_safe_dishes(
        items,
        SafetyPreferences(
            diet="jain",
            allergens=frozenset({"peanut", "gluten"}),
        ),
    )


def test_live_synthetic_users_are_distinct(
    guardian_context,
):
    session, user_a, user_b = guardian_context

    users = session.scalars(select(User).where(User.id.in_([user_a, user_b]))).all()

    assert len(users) == 2
    assert users[0].id != users[1].id
    assert users[0].email != users[1].email
    assert all(user.is_evaluation for user in users)
