"""Tests for authenticated discovery safety boundaries."""

from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest

from backend.app.guardrails.food_safety import (
    SafetyPreferences,
)
from backend.app.schemas.catalog import (
    DishSummary,
    MenuQuery,
    MenuResponse,
    PageMetadata,
    RestaurantAvailability,
    RestaurantSearchQuery,
    RestaurantSearchResponse,
)
from backend.app.services import protected_discovery as service
from backend.app.services.geospatial import (
    resolve_delivery_location,
)
from backend.app.services.user_preferences import (
    UserPreferences,
    UserPreferencesNotFoundError,
    load_user_preferences,
)

USER_ID = uuid4()


def profile_row(**changes):
    row = {
        "user_id": USER_ID,
        "diet": "veg",
        "city": "Bengaluru",
        "default_budget_paise": 30000,
        "allergen_id": "peanut",
    }

    row.update(changes)

    return row


def session_with_rows(rows):
    session = Mock()

    session.execute.return_value.mappings.return_value.all.return_value = rows

    return session


def test_load_stored_preferences():
    session = session_with_rows(
        [
            profile_row(allergen_id="peanut"),
            profile_row(allergen_id="gluten"),
        ]
    )

    result = load_user_preferences(
        session,
        user_id=USER_ID,
    )

    assert result.user_id == USER_ID
    assert result.safety.diet == "veg"
    assert result.safety.allergens == frozenset({"peanut", "gluten"})
    assert result.city == "Bengaluru"
    assert result.default_budget_paise == 30000
    assert session.execute.call_count == 1


def test_profile_without_allergens():
    session = session_with_rows([profile_row(allergen_id=None)])

    result = load_user_preferences(
        session,
        user_id=USER_ID,
    )

    assert result.safety.allergens == frozenset()


def test_optional_profile_preferences():
    session = session_with_rows(
        [
            profile_row(
                diet=None,
                city=None,
                default_budget_paise=None,
                allergen_id=None,
            )
        ]
    )

    result = load_user_preferences(
        session,
        user_id=USER_ID,
    )

    assert result.safety.diet is None
    assert result.city is None
    assert result.default_budget_paise is None


def test_missing_profile_rejected():
    session = session_with_rows([])

    with pytest.raises(UserPreferencesNotFoundError):
        load_user_preferences(
            session,
            user_id=USER_ID,
        )


@pytest.mark.parametrize(
    "user_id",
    [None, "", "invalid", 123],
)
def test_invalid_user_identifier(user_id):
    session = Mock()

    with pytest.raises(ValueError):
        load_user_preferences(
            session,
            user_id=user_id,
        )

    session.execute.assert_not_called()


@pytest.fixture
def protected_context(monkeypatch):
    session = Mock()

    location = resolve_delivery_location(city="Bengaluru")

    loader = Mock(
        return_value=UserPreferences(
            user_id=USER_ID,
            safety=SafetyPreferences(
                diet="veg",
                allergens=frozenset({"peanut"}),
            ),
            city="Bengaluru",
            default_budget_paise=30000,
        )
    )

    monkeypatch.setattr(
        service,
        "load_user_preferences",
        loader,
    )

    return session, location, loader


def empty_search_response():
    return RestaurantSearchResponse(
        items=[],
        pagination=PageMetadata(
            total=0,
            limit=20,
            offset=0,
            has_more=False,
        ),
    )


def menu_dish(**changes):
    payload = {
        "id": "D0001",
        "restaurant_id": "R001",
        "name": "Test Dish",
        "veg_type": "veg",
        "jain_friendly": False,
        "spice_level": 3,
        "price_paise": 15000,
        "prep_minutes": 15,
        "rating": Decimal("4.5"),
        "allergens": ["gluten"],
        "allergen_metadata_status": "known",
    }

    payload.update(changes)

    return DishSummary(**payload)


def menu_response(*items):
    return MenuResponse(
        restaurant_id="R001",
        restaurant_name="Test Restaurant",
        availability=RestaurantAvailability(
            is_open=True,
            reason="open",
        ),
        items=list(items),
        pagination=PageMetadata(
            total=len(items),
            limit=20,
            offset=0,
            has_more=False,
        ),
    )


def test_search_preserves_stored_restrictions(
    protected_context,
    monkeypatch,
):
    session, location, loader = protected_context

    search = Mock(return_value=empty_search_response())

    monkeypatch.setattr(
        service,
        "search_restaurants",
        search,
    )

    query = RestaurantSearchQuery(
        diet="nonveg",
        exclude_allergens=["gluten"],
        max_price_paise=25000,
    )

    service.search_restaurants_for_user(
        session,
        user_id=USER_ID,
        query=query,
        customer_location=location,
    )

    loader.assert_called_once_with(
        session,
        user_id=USER_ID,
    )

    effective = search.call_args.kwargs["query"]

    assert effective.diet == "veg"
    assert effective.exclude_allergens == [
        "gluten",
        "peanut",
    ]
    assert effective.max_price_paise == 25000
    assert query.diet == "nonveg"


def test_search_without_requested_restrictions(
    protected_context,
    monkeypatch,
):
    session, location, _ = protected_context

    search = Mock(return_value=empty_search_response())

    monkeypatch.setattr(
        service,
        "search_restaurants",
        search,
    )

    service.search_restaurants_for_user(
        session,
        user_id=USER_ID,
        query=RestaurantSearchQuery(),
        customer_location=location,
    )

    effective = search.call_args.kwargs["query"]

    assert effective.diet == "veg"
    assert effective.exclude_allergens == ["peanut"]


def test_stricter_requested_diet_preserved(
    protected_context,
    monkeypatch,
):
    session, location, _ = protected_context

    search = Mock(return_value=empty_search_response())

    monkeypatch.setattr(
        service,
        "search_restaurants",
        search,
    )

    service.search_restaurants_for_user(
        session,
        user_id=USER_ID,
        query=RestaurantSearchQuery(diet="jain"),
        customer_location=location,
    )

    assert search.call_args.kwargs["query"].diet == "jain"


def test_menu_preserves_stored_restrictions(
    protected_context,
    monkeypatch,
):
    session, location, loader = protected_context

    menu = Mock(return_value=menu_response(menu_dish(allergens=[])))

    monkeypatch.setattr(
        service,
        "get_menu",
        menu,
    )

    result = service.get_menu_for_user(
        session,
        user_id=USER_ID,
        restaurant_id="R001",
        query=MenuQuery(
            diet="nonveg",
            exclude_allergens=["gluten"],
        ),
        customer_location=location,
    )

    effective = menu.call_args.kwargs["query"]

    assert effective.diet == "veg"
    assert effective.exclude_allergens == [
        "gluten",
        "peanut",
    ]

    assert len(result.items) == 1

    loader.assert_called_once_with(
        session,
        user_id=USER_ID,
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"veg_type": "nonveg"},
        {"veg_type": "egg"},
        {"allergens": ["peanut"]},
        {
            "allergen_metadata_status": "unknown",
            "allergens": [],
        },
    ],
)
def test_unsafe_menu_response_rejected(
    protected_context,
    monkeypatch,
    changes,
):
    session, location, _ = protected_context

    menu = Mock(return_value=menu_response(menu_dish(**changes)))

    monkeypatch.setattr(
        service,
        "get_menu",
        menu,
    )

    with pytest.raises(service.DiscoverySafetyError):
        service.get_menu_for_user(
            session,
            user_id=USER_ID,
            restaurant_id="R001",
            query=MenuQuery(),
            customer_location=location,
        )


def test_requested_allergen_also_enforced(
    protected_context,
    monkeypatch,
):
    session, location, _ = protected_context

    monkeypatch.setattr(
        service,
        "get_menu",
        Mock(return_value=menu_response(menu_dish(allergens=["gluten"]))),
    )

    with pytest.raises(service.DiscoverySafetyError):
        service.get_menu_for_user(
            session,
            user_id=USER_ID,
            restaurant_id="R001",
            query=MenuQuery(exclude_allergens=["gluten"]),
            customer_location=location,
        )


def test_single_unsafe_item_rejects_menu(
    protected_context,
    monkeypatch,
):
    session, location, _ = protected_context

    monkeypatch.setattr(
        service,
        "get_menu",
        Mock(
            return_value=menu_response(
                menu_dish(),
                menu_dish(
                    id="D0002",
                    allergens=["peanut"],
                ),
            )
        ),
    )

    with pytest.raises(service.DiscoverySafetyError):
        service.get_menu_for_user(
            session,
            user_id=USER_ID,
            restaurant_id="R001",
            query=MenuQuery(),
            customer_location=location,
        )


def test_empty_safe_menu_allowed(
    protected_context,
    monkeypatch,
):
    session, location, _ = protected_context

    monkeypatch.setattr(
        service,
        "get_menu",
        Mock(return_value=menu_response()),
    )

    result = service.get_menu_for_user(
        session,
        user_id=USER_ID,
        restaurant_id="R001",
        query=MenuQuery(),
        customer_location=location,
    )

    assert result.items == []


@pytest.mark.parametrize(
    "operation",
    ["search", "menu"],
)
def test_missing_preferences_prevent_discovery(
    protected_context,
    monkeypatch,
    operation,
):
    session, location, loader = protected_context

    loader.side_effect = UserPreferencesNotFoundError("Profile not found.")

    search = Mock()
    menu = Mock()

    monkeypatch.setattr(
        service,
        "search_restaurants",
        search,
    )

    monkeypatch.setattr(
        service,
        "get_menu",
        menu,
    )

    with pytest.raises(UserPreferencesNotFoundError):
        if operation == "search":
            service.search_restaurants_for_user(
                session,
                user_id=USER_ID,
                query=RestaurantSearchQuery(),
                customer_location=location,
            )
        else:
            service.get_menu_for_user(
                session,
                user_id=USER_ID,
                restaurant_id="R001",
                query=MenuQuery(),
                customer_location=location,
            )

    search.assert_not_called()
    menu.assert_not_called()


def test_preferences_reloaded_for_every_request(
    protected_context,
    monkeypatch,
):
    session, location, loader = protected_context

    search = Mock(return_value=empty_search_response())

    monkeypatch.setattr(
        service,
        "search_restaurants",
        search,
    )

    for _ in range(2):
        service.search_restaurants_for_user(
            session,
            user_id=USER_ID,
            query=RestaurantSearchQuery(),
            customer_location=location,
        )

    assert loader.call_count == 2
