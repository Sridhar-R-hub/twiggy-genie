"""Authenticated catalog HTTP tests on the approved isolated PostgreSQL branch.

The existing auth integration fixtures enforce endpoint isolation, schema
revision, empty auth tables, and catalog fingerprint preservation.
"""

import secrets
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from backend.app.guardrails.food_safety import (
    SafetyPreferences,
    evaluate_food_safety,
)
from backend.app.models import Address, Profile, ProfileAllergen, Restaurant, User
from backend.app.schemas.catalog import (
    MenuResponse,
    RestaurantSearchResponse,
    RestaurantSummary,
)
from backend.app.security.passwords import hash_password
from backend.app.security.tokens import create_access_token
from backend.app.services.ranking import RankingMode, rank_dish, rank_restaurant

SEARCH = "/api/restaurants"
DETAIL = "/api/restaurants/R001"
MENU = "/api/restaurants/R001/menu"
STRATEGIES = ("auto", *(mode.value for mode in RankingMode))


@dataclass(frozen=True)
class SyntheticIdentity:
    user_id: UUID
    address_id: UUID
    diet: str
    allergen: str


@pytest.fixture(scope="module")
def catalog_live_users(auth_test_database):
    """Create only two synthetic accounts; delete only their own records."""
    identities = (
        SyntheticIdentity(uuid4(), uuid4(), "veg", "peanut"),
        SyntheticIdentity(uuid4(), uuid4(), "nonveg", "dairy"),
    )
    user_ids = [identity.user_id for identity in identities]
    created = False

    try:
        with auth_test_database.session_factory() as session, session.begin():
            for identity in identities:
                session.add(
                    User(
                        id=identity.user_id,
                        email=f"catalog-live+{identity.user_id.hex}@example.test",
                        password_hash=hash_password(secrets.token_urlsafe(32)),
                        is_active=True,
                        is_evaluation=True,
                    )
                )

            # Persist each parent table before its foreign-key dependents.
            session.flush()
            for identity in identities:
                session.add(
                    Profile(
                        user_id=identity.user_id,
                        city="Bengaluru",
                        diet=identity.diet,
                    )
                )
                session.add(
                    Address(
                        id=identity.address_id,
                        user_id=identity.user_id,
                        label="Catalog integration test",
                        address="Synthetic catalog delivery address",
                        city="Bengaluru",
                        latitude=12.9716,
                        longitude=77.5946,
                        is_default=True,
                    )
                )

            session.flush()
            for identity in identities:
                session.add(
                    ProfileAllergen(
                        user_id=identity.user_id,
                        allergen_id=identity.allergen,
                    )
                )
        created = True
        yield identities

    finally:
        if created:
            # Never truncate tables or delete unrelated test/user records.
            with auth_test_database.session_factory() as session, session.begin():
                for model, column in (
                    (ProfileAllergen, ProfileAllergen.user_id),
                    (Address, Address.user_id),
                    (Profile, Profile.user_id),
                    (User, User.id),
                ):
                    session.execute(delete(model).where(column.in_(user_ids)))


@pytest.fixture
def catalog_live(live_auth_client, catalog_live_users):
    """Use the app's actual bearer authentication against the live test DB."""
    tokens = [
        {
            "Authorization": "Bearer "
            + create_access_token(identity.user_id, live_auth_client.app.state.settings)
        }
        for identity in catalog_live_users
    ]
    return live_auth_client, catalog_live_users, tokens


def search(client, headers, **params):
    response = client.get(
        SEARCH,
        headers=headers,
        params={"open_only": False, "limit": 100, **params},
    )
    assert response.status_code == 200, response.json()
    return RestaurantSearchResponse.model_validate_json(response.text)


def menu(client, headers, restaurant_id, **params):
    response = client.get(
        f"{SEARCH}/{restaurant_id}/menu",
        headers=headers,
        params={"limit": 100, **params},
    )
    assert response.status_code == 200, response.json()
    return MenuResponse.model_validate_json(response.text)


def assert_safe_menu(result, identity, *, extra_allergens=()):
    """Independently check every returned dish with the synthetic restrictions."""
    safety = SafetyPreferences(
        diet=identity.diet,
        allergens=frozenset({identity.allergen, *extra_allergens}),
    )
    assert result.items
    assert result.pagination.total == len(result.items)
    assert not result.pagination.has_more
    assert len({item.id for item in result.items}) == len(result.items)
    for item in result.items:
        assert item.restaurant_id == result.restaurant_id
        decision = evaluate_food_safety(
            preferences=safety,
            veg_type=item.veg_type,
            jain_friendly=item.jain_friendly,
            allergens=item.allergens,
            allergen_metadata_status=item.allergen_metadata_status,
        )
        assert decision.allowed, item.id


def assert_restaurant_ranking(result, selected_mode):
    keys = []
    for restaurant in result.items:
        assert restaurant.ranking is not None
        expected = rank_restaurant(restaurant, mode=selected_mode)
        assert restaurant.ranking.mode == selected_mode
        assert restaurant.ranking.total_score == expected.total_score
        assert restaurant.ranking.score_out_of_100 == expected.score_out_of_100
        keys.append(
            (
                not restaurant.availability.is_open,
                -expected.total_score,
                -restaurant.rating,
                restaurant.id,
            )
        )
    assert keys == sorted(keys)


def assert_menu_ranking(result, selected_mode):
    keys = []
    for dish in result.items:
        assert dish.ranking is not None
        expected = rank_dish(dish, mode=selected_mode)
        assert dish.ranking.mode == selected_mode
        assert dish.ranking.total_score == expected.total_score
        assert dish.ranking.score_out_of_100 == expected.score_out_of_100
        keys.append((-expected.total_score, -dish.rating, dish.id))
    assert keys == sorted(keys)


@pytest.mark.parametrize("path", [SEARCH, SEARCH + "/search", DETAIL, MENU])
def test_live_catalog_requires_authentication(live_auth_client, path):
    response = live_auth_client.get(path)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_failed"
    assert response.headers["www-authenticate"] == "Bearer"


def test_live_catalog_search_uses_owned_delivery_address(catalog_live):
    client, identities, headers = catalog_live
    result = search(
        client,
        headers[0],
        address_id=str(identities[0].address_id),
        ranking_mode="quality",
    )
    assert result.items
    assert result.pagination.total == len(result.items)
    assert all(item.city == "Bengaluru" for item in result.items)
    assert all(
        item.delivery_estimate.location_source == "delivery_address"
        for item in result.items
    )
    assert_restaurant_ranking(result, "quality")


def test_live_catalog_details_match_protected_menu(catalog_live):
    client, identities, headers = catalog_live
    result = search(client, headers[0])
    assert result.items
    restaurant = result.items[0]

    menu_result = menu(client, headers[0], restaurant.id, ranking_mode="quality")
    assert_safe_menu(menu_result, identities[0])
    assert_menu_ranking(menu_result, "quality")

    response = client.get(f"{SEARCH}/{restaurant.id}", headers=headers[0])
    assert response.status_code == 200, response.json()
    details = RestaurantSummary.model_validate_json(response.text)
    assert details.id == restaurant.id
    assert details.name == restaurant.name
    assert details.matching_dish_count == len(menu_result.items)
    assert details.matching_dish_count == restaurant.matching_dish_count
    assert details.min_matching_price_paise == min(
        dish.price_paise for dish in menu_result.items
    )
    assert details.delivery_estimate.eta_minutes == min(
        dish.delivery_estimate.eta_minutes for dish in menu_result.items
    )
    assert details.ranking is None
    assert "Synthetic catalog delivery address" not in response.text


@pytest.mark.parametrize("path", [SEARCH, DETAIL, MENU])
def test_live_catalog_rejects_foreign_addresses(catalog_live, path):
    client, identities, headers = catalog_live
    responses = [
        client.get(
            path,
            headers=headers[0],
            params={"address_id": str(address_id)},
        )
        for address_id in (identities[1].address_id, uuid4())
    ]
    assert [response.status_code for response in responses] == [404, 404]
    assert responses[0].json() == responses[1].json()
    assert responses[0].json()["error"]["code"] == "address_not_found"


def test_live_catalog_city_override_cannot_use_cross_city_coordinates(catalog_live):
    client, identities, headers = catalog_live
    result = search(client, headers[0], city="Mumbai")
    assert result.items
    assert all(item.city == "Mumbai" for item in result.items)
    assert all(
        item.delivery_estimate.location_source == "city_center" for item in result.items
    )

    response = client.get(
        SEARCH,
        headers=headers[0],
        params={"city": "Mumbai", "address_id": str(identities[0].address_id)},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "delivery_city_mismatch"


def test_live_catalog_explicit_strategies_preserve_eligible_items(catalog_live):
    client, identities, headers = catalog_live
    baseline = search(client, headers[0])
    assert baseline.items
    eligible = {item.id for item in baseline.items}
    restaurant_id = baseline.items[0].id
    baseline_menu = menu(client, headers[0], restaurant_id)
    eligible_dishes = {item.id for item in baseline_menu.items}

    for strategy in STRATEGIES:
        selected = "balanced" if strategy == "auto" else strategy
        result = search(client, headers[0], ranking_mode=strategy)
        assert {item.id for item in result.items} == eligible
        assert_restaurant_ranking(result, selected)

        menu_result = menu(client, headers[0], restaurant_id, ranking_mode=strategy)
        assert {item.id for item in menu_result.items} == eligible_dishes
        assert_safe_menu(menu_result, identities[0])
        assert_menu_ranking(menu_result, selected)


@pytest.mark.parametrize(
    ("constraints", "selected"),
    [
        ({"max_price_paise": 20000}, "budget"),
        ({"max_eta_minutes": 30}, "express"),
        ({"max_price_paise": 20000, "max_eta_minutes": 30}, "balanced"),
    ],
)
def test_live_catalog_auto_strategy_and_hard_constraints(
    catalog_live, constraints, selected
):
    client, identities, headers = catalog_live
    result = search(client, headers[0], ranking_mode="auto", **constraints)
    assert_restaurant_ranking(result, selected)

    for restaurant in result.items:
        if "max_price_paise" in constraints:
            assert restaurant.min_matching_price_paise <= constraints["max_price_paise"]
        if "max_eta_minutes" in constraints:
            assert (
                restaurant.delivery_estimate.eta_minutes
                <= constraints["max_eta_minutes"]
            )

    # A legitimate empty response must not be weakened to create results.
    if not result.items:
        assert result.pagination.total == 0
        return

    menu_result = menu(
        client,
        headers[0],
        result.items[0].id,
        ranking_mode="auto",
        **constraints,
    )
    assert_safe_menu(menu_result, identities[0])
    assert_menu_ranking(menu_result, selected)
    assert menu_result.pagination.total == result.items[0].matching_dish_count

    for dish in menu_result.items:
        if "max_price_paise" in constraints:
            assert dish.price_paise <= constraints["max_price_paise"]
        if "max_eta_minutes" in constraints:
            assert dish.delivery_estimate.eta_minutes <= constraints["max_eta_minutes"]


def test_live_catalog_pagination_preserves_deterministic_explicit_order(catalog_live):
    client, _, headers = catalog_live
    complete = search(client, headers[0], sort_by="rating")
    assert complete.pagination.total >= 2
    first = search(client, headers[0], sort_by="rating", limit=1)
    second = search(client, headers[0], sort_by="rating", limit=1, offset=1)

    assert (
        first.pagination.total == second.pagination.total == complete.pagination.total
    )
    assert first.pagination.has_more
    assert first.items[0].id == complete.items[0].id
    assert second.items[0].id == complete.items[1].id
    assert first.items[0].ranking is None
    assert second.items[0].ranking is None


def test_live_catalog_preferences_are_user_scoped(catalog_live):
    client, identities, headers = catalog_live

    for identity, auth_headers in zip(identities, headers, strict=True):
        result = search(
            client,
            auth_headers,
            diet="nonveg",
            exclude_allergens="gluten",
            ranking_mode="budget",
        )
        assert result.items
        menu_result = menu(
            client,
            auth_headers,
            result.items[0].id,
            diet="nonveg",
            exclude_allergens="gluten",
            ranking_mode="budget",
        )
        assert_safe_menu(menu_result, identity, extra_allergens=("gluten",))
        assert_menu_ranking(menu_result, "budget")


def test_live_catalog_unknown_restaurant_is_not_found(catalog_live, auth_test_database):
    client, _, headers = catalog_live
    with auth_test_database.session_factory() as session:
        existing_ids = set(session.scalars(select(Restaurant.id)).all())
    unknown_id = next(
        f"R{index:03d}"
        for index in range(999, -1, -1)
        if f"R{index:03d}" not in existing_ids
    )
    response = client.get(f"{SEARCH}/{unknown_id}/menu", headers=headers[0])
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "restaurant_not_found"
