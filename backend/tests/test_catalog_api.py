"""Authenticated catalog HTTP regression tests without external services."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from backend.app.api.routes import catalog as routes
from backend.app.models import Address, Profile, ProfileAllergen, User
from backend.app.schemas.catalog import (
    DeliveryEstimate,
    DishSummary,
    MenuResponse,
    PageMetadata,
    RankingExplanation,
    RestaurantAvailability,
    RestaurantSearchResponse,
    RestaurantSummary,
)
from backend.app.security.tokens import create_access_token
from backend.app.services import protected_discovery as protected
from backend.app.services.menu import (
    RestaurantCityMismatchError,
    RestaurantNotFoundError,
)
from backend.app.services.ranking import rank_dish, rank_restaurant

SEARCH = "/api/restaurants"
DETAIL = "/api/restaurants/R001"
MENU = "/api/restaurants/R001/menu"
OPEN = RestaurantAvailability(is_open=True, reason="open")


def _new_user(session_factory, client, *, city="Bengaluru", profile=True):
    user_id = uuid4()
    with session_factory.begin() as session:
        session.add(
            User(
                id=user_id,
                email=f"{user_id.hex}@example.test",
                password_hash="unused-test-password-hash",
                is_active=True,
                is_evaluation=False,
            )
        )
        session.flush()
        if profile:
            session.add(Profile(user_id=user_id, city=city, diet="veg"))
            session.flush()
            session.add(ProfileAllergen(user_id=user_id, allergen_id="peanut"))
    token = create_access_token(user_id, client.app.state.settings)
    return user_id, {"Authorization": f"Bearer {token}"}


def _new_address(
    session_factory,
    user_id,
    *,
    city="Bengaluru",
    latitude=12.95,
    longitude=77.60,
    default=False,
):
    address_id = uuid4()
    with session_factory.begin() as session:
        session.add(
            Address(
                id=address_id,
                user_id=user_id,
                label="Home",
                address="Test delivery address",
                city=city,
                latitude=latitude,
                longitude=longitude,
                is_default=default,
            )
        )
    return address_id


def _page(query, total):
    return PageMetadata(
        total=total,
        limit=query.limit,
        offset=query.offset,
        has_more=query.offset + query.limit < total,
    )


def _estimate(source, prep=10):
    return DeliveryEstimate(
        distance_km=1.25,
        travel_minutes=8,
        prep_minutes=prep,
        eta_minutes=prep + 8,
        location_source=source,
    )


def _search_result(session, *, query, customer_location, **_):
    summary = RestaurantSummary(
        id="R001",
        name="Test Kitchen",
        city=customer_location.city,
        cuisine="Indian",
        rating=Decimal("4.5"),
        price_band=2,
        open_hours="10:00-23:00",
        availability=OPEN,
        matching_dish_count=2,
        min_matching_price_paise=12000,
        delivery_estimate=_estimate(customer_location.source),
    )
    if query.sort_by == "recommended":
        mode = "balanced" if query.ranking_mode == "auto" else query.ranking_mode
        summary = summary.model_copy(
            update={
                "ranking": RankingExplanation.model_validate(
                    rank_restaurant(summary, mode=mode)
                )
            }
        )
    return RestaurantSearchResponse(
        items=[summary] if query.offset == 0 else [],
        pagination=_page(query, 1),
    )


def _dish(dish_id, price, prep, location):
    return DishSummary(
        id=dish_id,
        restaurant_id="R001",
        name="Test Dish",
        veg_type="veg",
        jain_friendly=False,
        spice_level=2,
        price_paise=price,
        prep_minutes=prep,
        rating=Decimal("4.5"),
        allergens=["dairy"],
        allergen_metadata_status="known",
        delivery_estimate=_estimate(location.source, prep),
    )


def _menu_result(session, *, restaurant_id, query, customer_location, **_):
    dishes = [
        _dish("D0001", 16000, 10, customer_location),
        _dish("D0002", 12000, 20, customer_location),
    ]
    if query.sort_by == "recommended":
        mode = "balanced" if query.ranking_mode == "auto" else query.ranking_mode
        dishes = [
            dish.model_copy(
                update={
                    "ranking": RankingExplanation.model_validate(
                        rank_dish(dish, mode=mode)
                    )
                }
            )
            for dish in dishes
        ]

    return MenuResponse(
        restaurant_id=restaurant_id,
        restaurant_name="Test Kitchen",
        availability=OPEN,
        items=dishes[query.offset : query.offset + query.limit],
        pagination=_page(query, len(dishes)),
    )


@pytest.fixture
def catalog_client(auth_client, monkeypatch):
    """Use real auth, ownership SQL, and Guardian; stub catalog data only."""
    client, session_factory = auth_client
    user_id, headers = _new_user(session_factory, client)

    search = Mock(side_effect=_search_result)
    menu = Mock(side_effect=_menu_result)
    record = Mock(
        return_value=SimpleNamespace(
            id="R001",
            name="Test Kitchen",
            city="Bengaluru",
            cuisine="Indian",
            rating=Decimal("4.5"),
            price_band=2,
            open_hours="10:00-23:00",
        )
    )
    monkeypatch.setattr(protected, "search_restaurants", search)
    monkeypatch.setattr(protected, "get_menu", menu)
    monkeypatch.setattr(routes, "get_restaurant_record", record)

    return SimpleNamespace(
        client=client,
        session_factory=session_factory,
        user_id=user_id,
        headers=headers,
        search=search,
        menu=menu,
        record=record,
    )


@pytest.mark.parametrize("path", [SEARCH, SEARCH + "/search", DETAIL, MENU])
def test_catalog_routes_require_authentication(catalog_client, path):
    response = catalog_client.client.get(path)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_failed"
    assert response.headers["www-authenticate"] == "Bearer"
    catalog_client.search.assert_not_called()
    catalog_client.menu.assert_not_called()


def test_search_preserves_guardian_filters_and_ranking(catalog_client):
    response = catalog_client.client.get(
        SEARCH,
        headers=catalog_client.headers,
        params=[
            ("city", "bangalore"),
            ("diet", "nonveg"),
            ("exclude_allergens", "gluten"),
            ("exclude_allergens", "soy"),
            ("ranking_mode", "quality"),
            ("max_price_paise", "20000"),
            ("max_eta_minutes", "30"),
            ("limit", "5"),
        ],
    )
    assert response.status_code == 200, response.json()
    payload = response.json()
    assert payload["pagination"]["limit"] == 5
    assert payload["items"][0]["ranking"]["mode"] == "quality"

    call = catalog_client.search.call_args.kwargs
    effective = call["query"]
    assert effective.diet == "veg"
    assert effective.exclude_allergens == ["gluten", "peanut", "soy"]
    assert effective.ranking_mode == "quality"
    assert effective.max_price_paise == 20000
    assert effective.max_eta_minutes == 30
    assert effective.city == "Bengaluru"
    assert call["customer_location"].city == "Bengaluru"
    assert call["customer_location"].source == "city_center"


def test_search_alias_matches_canonical_path(catalog_client):
    first = catalog_client.client.get(SEARCH, headers=catalog_client.headers)
    second = catalog_client.client.get(
        SEARCH + "/search", headers=catalog_client.headers
    )
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()


def test_menu_preserves_guardian_filters_and_ranking(catalog_client):
    response = catalog_client.client.get(
        MENU,
        headers=catalog_client.headers,
        params={
            "diet": "nonveg",
            "exclude_allergens": "gluten",
            "ranking_mode": "budget",
            "limit": 10,
        },
    )
    assert response.status_code == 200, response.json()
    assert response.json()["items"][0]["ranking"]["mode"] == "budget"
    effective = catalog_client.menu.call_args.kwargs["query"]
    assert effective.diet == "veg"
    assert effective.exclude_allergens == ["gluten", "peanut"]
    assert effective.ranking_mode == "budget"


@pytest.mark.parametrize(
    ("path", "params"),
    [
        (SEARCH, {"city": "Atlantis"}),
        (MENU, {"city": "Atlantis"}),
        (SEARCH, {"limit": 0}),
        (MENU, {"limit": 101}),
        (SEARCH, {"ranking_mode": "invalid"}),
        (MENU, {"diet": "invalid"}),
        (SEARCH, {"max_price_paise": -1}),
        (MENU, {"max_eta_minutes": 0}),
        (SEARCH, {"min_price_paise": 20000, "max_price_paise": 10000}),
        (MENU, {"exclude_allergens": ["peanut", "peanut"]}),
        (SEARCH, {"user_id": "spoofed"}),
        (MENU, {"latitude": 12.9, "longitude": 77.6}),
        (DETAIL, {"address_id": "not-a-uuid"}),
        (DETAIL, {"ranking_mode": "quality"}),
        ("/api/restaurants/INVALID", {}),
        ("/api/restaurants/R1/menu", {}),
    ],
)
def test_invalid_requests_are_rejected(catalog_client, path, params):
    response = catalog_client.client.get(
        path, headers=catalog_client.headers, params=params
    )
    assert response.status_code == 422, response.json()
    assert response.json()["error"]["code"] == "validation_error"
    catalog_client.search.assert_not_called()
    catalog_client.menu.assert_not_called()


def test_owned_address_coordinates_are_used(catalog_client):
    address_id = _new_address(catalog_client.session_factory, catalog_client.user_id)
    response = catalog_client.client.get(
        SEARCH,
        headers=catalog_client.headers,
        params={"address_id": str(address_id)},
    )
    assert response.status_code == 200
    location = catalog_client.search.call_args.kwargs["customer_location"]
    assert location.source == "delivery_address"
    assert location.latitude == pytest.approx(12.95)
    assert location.longitude == pytest.approx(77.60)
    assert location.city == "Bengaluru"
    assert "address" not in response.json()["items"][0]


@pytest.mark.parametrize("path", [SEARCH, DETAIL, MENU])
def test_foreign_and_missing_address_are_indistinguishable(catalog_client, path):
    other_id, _ = _new_user(catalog_client.session_factory, catalog_client.client)
    foreign_id = _new_address(catalog_client.session_factory, other_id)

    responses = [
        catalog_client.client.get(
            path,
            headers=catalog_client.headers,
            params={"address_id": str(address_id)},
        )
        for address_id in (foreign_id, uuid4())
    ]
    assert [response.status_code for response in responses] == [404, 404]
    assert responses[0].json() == responses[1].json()
    assert responses[0].json()["error"]["code"] == "address_not_found"
    catalog_client.search.assert_not_called()
    catalog_client.menu.assert_not_called()


def test_explicit_address_city_mismatch_rejected(catalog_client):
    address_id = _new_address(catalog_client.session_factory, catalog_client.user_id)
    response = catalog_client.client.get(
        SEARCH,
        headers=catalog_client.headers,
        params={"city": "Mumbai", "address_id": str(address_id)},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "delivery_city_mismatch"
    catalog_client.search.assert_not_called()


def test_default_address_precedes_profile_city(catalog_client):
    _new_address(
        catalog_client.session_factory,
        catalog_client.user_id,
        city="Mumbai",
        latitude=19.08,
        longitude=72.88,
        default=True,
    )
    response = catalog_client.client.get(SEARCH, headers=catalog_client.headers)
    assert response.status_code == 200
    location = catalog_client.search.call_args.kwargs["customer_location"]
    assert location.city == "Mumbai"
    assert location.source == "delivery_address"


def test_requested_city_does_not_use_unrelated_default_coordinates(catalog_client):
    _new_address(
        catalog_client.session_factory,
        catalog_client.user_id,
        city="Mumbai",
        latitude=19.08,
        longitude=72.88,
        default=True,
    )
    response = catalog_client.client.get(
        SEARCH, headers=catalog_client.headers, params={"city": "Bengaluru"}
    )
    assert response.status_code == 200
    location = catalog_client.search.call_args.kwargs["customer_location"]
    assert location.city == "Bengaluru"
    assert location.source == "city_center"
    assert location.latitude == pytest.approx(12.9716)
    assert location.longitude == pytest.approx(77.5946)


def test_matching_default_coordinates_are_used(catalog_client):
    _new_address(catalog_client.session_factory, catalog_client.user_id, default=True)
    response = catalog_client.client.get(
        SEARCH, headers=catalog_client.headers, params={"city": "Bengaluru"}
    )
    assert response.status_code == 200
    assert (
        catalog_client.search.call_args.kwargs["customer_location"].source
        == "delivery_address"
    )


def test_address_without_coordinates_uses_city_center(catalog_client):
    address_id = _new_address(
        catalog_client.session_factory,
        catalog_client.user_id,
        latitude=None,
        longitude=None,
    )
    response = catalog_client.client.get(
        MENU,
        headers=catalog_client.headers,
        params={"address_id": str(address_id)},
    )
    assert response.status_code == 200
    assert (
        catalog_client.menu.call_args.kwargs["customer_location"].source
        == "city_center"
    )


def test_no_city_requires_location(catalog_client):
    _, headers = _new_user(
        catalog_client.session_factory, catalog_client.client, city=None
    )
    response = catalog_client.client.get(SEARCH, headers=headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "delivery_location_required"


@pytest.mark.parametrize("params", [{}, {"city": "Bengaluru"}])
def test_missing_profile_fails_closed(catalog_client, params):
    _, headers = _new_user(
        catalog_client.session_factory, catalog_client.client, profile=False
    )
    response = catalog_client.client.get(SEARCH, headers=headers, params=params)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "profile_required"
    catalog_client.search.assert_not_called()


def test_restaurant_details_aggregate_protected_menu(catalog_client):
    response = catalog_client.client.get(DETAIL, headers=catalog_client.headers)
    assert response.status_code == 200, response.json()
    payload = response.json()
    assert payload["id"] == "R001"
    assert payload["matching_dish_count"] == 2
    assert payload["min_matching_price_paise"] == 12000
    assert payload["delivery_estimate"]["eta_minutes"] == 18
    assert payload["ranking"] is None
    assert "source_payload" not in payload
    assert catalog_client.menu.call_args.kwargs["query"].diet == "veg"
    assert catalog_client.menu.call_args.kwargs["query"].exclude_allergens == ["peanut"]


def test_empty_safe_menu_gives_zero_detail_matches(catalog_client):
    def empty(session, *, restaurant_id, query, **_):
        return MenuResponse(
            restaurant_id=restaurant_id,
            restaurant_name="Test Kitchen",
            availability=OPEN,
            items=[],
            pagination=_page(query, 0),
        )

    catalog_client.menu.side_effect = empty
    response = catalog_client.client.get(DETAIL, headers=catalog_client.headers)
    assert response.status_code == 200
    assert response.json()["matching_dish_count"] == 0
    assert response.json()["delivery_estimate"] is None
    assert response.json()["min_matching_price_paise"] is None


@pytest.mark.parametrize("path", [DETAIL, MENU])
def test_unsafe_dish_fails_closed(catalog_client, path):
    def unsafe(session, *, restaurant_id, query, customer_location, **_):
        item = _dish("D0001", 12000, 10, customer_location).model_copy(
            update={"allergens": ["peanut"]}
        )
        return MenuResponse(
            restaurant_id=restaurant_id,
            restaurant_name="Test Kitchen",
            availability=OPEN,
            items=[item],
            pagination=_page(query, 1),
        )

    catalog_client.menu.side_effect = unsafe
    response = catalog_client.client.get(path, headers=catalog_client.headers)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "discovery_safety_failed"
    assert "D0001" not in response.text
    assert "peanut" not in response.text


@pytest.mark.parametrize(
    ("error", "status_code", "code"),
    [
        (RestaurantNotFoundError("private detail"), 404, "restaurant_not_found"),
        (
            RestaurantCityMismatchError("private detail"),
            422,
            "restaurant_city_mismatch",
        ),
    ],
)
def test_menu_errors_are_sanitized(catalog_client, error, status_code, code):
    catalog_client.menu.side_effect = error
    response = catalog_client.client.get(MENU, headers=catalog_client.headers)
    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
    assert "private detail" not in response.text


def test_missing_restaurant_detail(catalog_client):
    catalog_client.record.return_value = None
    response = catalog_client.client.get(DETAIL, headers=catalog_client.headers)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "restaurant_not_found"
    catalog_client.menu.assert_not_called()


def test_cross_city_detail_rejected(catalog_client):
    response = catalog_client.client.get(
        DETAIL, headers=catalog_client.headers, params={"city": "Delhi"}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "restaurant_city_mismatch"
    catalog_client.menu.assert_not_called()


def test_discovery_preserves_user_record_counts(catalog_client):
    def counts():
        with catalog_client.session_factory() as session:
            return tuple(
                session.scalar(select(func.count()).select_from(model))
                for model in (User, Profile, ProfileAllergen, Address)
            )

    before = counts()
    for path in (SEARCH, DETAIL, MENU):
        response = catalog_client.client.get(path, headers=catalog_client.headers)
        assert response.status_code == 200
    assert counts() == before


def test_catalog_openapi_uses_bearer_security(catalog_client):
    response = catalog_client.client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    for path in (
        SEARCH,
        "/api/restaurants/{restaurant_id}",
        "/api/restaurants/{restaurant_id}/menu",
    ):
        assert {"BearerAuth": []} in schema["paths"][path]["get"]["security"]
    query_names = {
        parameter["name"] for parameter in schema["paths"][SEARCH]["get"]["parameters"]
    }
    assert {"city", "address_id", "ranking_mode", "exclude_allergens"} <= query_names


def test_profile_city_used_when_no_address(catalog_client):
    _, headers = _new_user(
        catalog_client.session_factory, catalog_client.client, city="Delhi"
    )
    response = catalog_client.client.get(SEARCH, headers=headers)
    assert response.status_code == 200
    location = catalog_client.search.call_args.kwargs["customer_location"]
    assert location.city == "Delhi"
    assert location.source == "city_center"


def test_preferences_are_scoped_to_each_authenticated_user(catalog_client):
    other_id, headers = _new_user(catalog_client.session_factory, catalog_client.client)
    with catalog_client.session_factory.begin() as session:
        session.get(Profile, other_id).diet = "jain"
        previous = session.scalar(
            select(ProfileAllergen).where(
                ProfileAllergen.user_id == other_id,
                ProfileAllergen.allergen_id == "peanut",
            )
        )
        assert previous is not None
        session.delete(previous)
        session.add(ProfileAllergen(user_id=other_id, allergen_id="soy"))
    first = catalog_client.client.get(SEARCH, headers=catalog_client.headers)
    assert first.status_code == 200
    first_query = catalog_client.search.call_args.kwargs["query"]
    second = catalog_client.client.get(SEARCH, headers=headers)
    assert second.status_code == 200
    second_query = catalog_client.search.call_args.kwargs["query"]

    assert first_query.diet == "veg"
    assert first_query.exclude_allergens == ["peanut"]
    assert second_query.diet == "jain"
    assert second_query.exclude_allergens == ["soy"]


def test_detail_aggregates_all_menu_pages(catalog_client):
    def paginated(session, *, restaurant_id, query, customer_location, **_):
        dishes = [
            _dish(f"D{i:04d}", 9000 if i == 101 else 12000, 10, customer_location)
            for i in range(1, 102)
        ]
        return MenuResponse(
            restaurant_id=restaurant_id,
            restaurant_name="Test Kitchen",
            availability=OPEN,
            items=dishes[query.offset : query.offset + query.limit],
            pagination=_page(query, len(dishes)),
        )

    catalog_client.menu.side_effect = paginated
    response = catalog_client.client.get(DETAIL, headers=catalog_client.headers)
    assert response.status_code == 200, response.json()
    assert response.json()["matching_dish_count"] == 101
    assert response.json()["min_matching_price_paise"] == 9000
    assert catalog_client.menu.call_count == 2


def test_unsupported_owned_address_fails_safely(catalog_client):
    address_id = _new_address(
        catalog_client.session_factory,
        catalog_client.user_id,
        city="Unsupported City",
    )
    response = catalog_client.client.get(
        SEARCH,
        headers=catalog_client.headers,
        params={"address_id": str(address_id)},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_delivery_location"
    assert "Unsupported City" not in response.text
    catalog_client.search.assert_not_called()
