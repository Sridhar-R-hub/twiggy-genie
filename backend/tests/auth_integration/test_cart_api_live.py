"""Opt-in authenticated cart API tests against the approved isolated PostgreSQL."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from backend.app.models import Cart, CartItem, ProfileAllergen
from backend.app.security.tokens import create_access_token
from backend.app.services import cart as cart_service
from backend.tests.auth_integration.test_cart_service_live import NOW
from backend.tests.auth_integration.test_cart_service_live import live_cart as live_cart

CART = "/api/cart"
ITEMS = f"{CART}/items"
EMPTY = {"cart_id": None, "version": 0}


@pytest.fixture
def live_cart_api(live_cart, live_auth_client, monkeypatch):
    """Use the production session pattern and existing guarded synthetic owners."""
    monkeypatch.setattr(cart_service, "current_utc_time", lambda: NOW)
    database, owners, dish_id, price, allergen = live_cart
    settings = live_auth_client.app.state.settings
    headers = [
        {"Authorization": f"Bearer {create_access_token(owner, settings)}"}
        for owner in owners
    ]
    return live_auth_client, headers, database, owners, dish_id, price, allergen


def read(api, owner=0):
    client, headers, *_ = api
    return checked(client.get(CART, headers=headers[owner]))


def add(api, expected=EMPTY, quantity=1, owner=0):
    client, headers, _, _, dish_id, *_ = api
    return client.post(
        ITEMS,
        headers=headers[owner],
        json={"expected": expected, "dish_id": dish_id, "quantity": quantity},
    )


def update(api, item_id, expected, quantity, owner=0):
    client, headers, *_ = api
    return client.patch(
        f"{ITEMS}/{item_id}",
        headers=headers[owner],
        json={"expected": expected, "quantity": quantity},
    )


def remove(api, item_id, expected, owner=0):
    client, headers, *_ = api
    return client.delete(f"{ITEMS}/{item_id}", headers=headers[owner], params=expected)


def assess(api, expected, owner=0, **kwargs):
    client, headers, *_ = api
    return client.post(
        f"{CART}/revalidate",
        headers=headers[owner],
        json={"expected": expected, **kwargs},
    )


def checked(response):
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def test_pg_http_cart_lifecycle(live_cart_api):
    api = live_cart_api
    _, _, database, owners, dish_id, price, _ = api
    assert read(api)["revision"] == EMPTY
    first = checked(add(api, quantity=2))
    assert first["subtotal_paise"] == price * 2
    assert first["revision"]["version"] == 1
    item_id = first["items"][0]["item_id"]
    with database.session() as session:
        stored = session.get(Cart, UUID(first["revision"]["cart_id"]))
        line = session.get(CartItem, UUID(item_id))
        assert stored.user_id == owners[0]
        assert line.cart_id == stored.id
        assert line.dish_id == dish_id
        assert line.quantity == 2
    merged = checked(add(api, first["revision"]))
    assert merged["items"][0]["item_id"] == item_id
    assert merged["subtotal_paise"] == price * 3
    assert merged["revision"]["version"] == 2
    modified = checked(update(api, item_id, merged["revision"], 1))
    assert modified["subtotal_paise"] == price
    assert modified["revision"]["version"] == 3
    assert checked(update(api, item_id, modified["revision"], 1)) == modified
    cleared = checked(remove(api, item_id, modified["revision"]))
    assert cleared["items"] == []
    assert cleared["revision"]["version"] == 4
    assert cleared["subtotal_paise"] == 0
    assert read(api) == cleared
    with database.session() as session:
        assert session.get(CartItem, UUID(item_id)) is None
        assert (
            session.scalar(
                select(Cart.version).where(
                    Cart.id == UUID(cleared["revision"]["cart_id"])
                )
            )
            == 4
        )


def test_pg_http_owner_isolation_and_stale_revision(live_cart_api):
    api = live_cart_api
    a = checked(add(api))
    b = checked(add(api, owner=1))
    item_id = a["items"][0]["item_id"]
    foreign = update(api, item_id, b["revision"], 2, owner=1)
    missing = update(api, uuid4(), b["revision"], 2, owner=1)
    assert_error(foreign, 404, "cart_item_not_found")
    assert foreign.json() == missing.json()
    assert_error(
        remove(api, item_id, b["revision"], owner=1), 404, "cart_item_not_found"
    )
    assert_error(
        update(api, item_id, a["revision"], 2, owner=1), 409, "cart_version_conflict"
    )
    assert_error(add(api), 409, "cart_version_conflict")
    assert_error(assess(api, a["revision"], owner=1), 409, "cart_version_conflict")
    assert read(api) == a
    assert read(api, 1) == b


def test_pg_http_revalidation_and_changed_allergen(live_cart_api):
    api = live_cart_api
    _, _, database, owners, _, price, allergen = api
    first = checked(add(api, quantity=2))
    revision = first["revision"]
    initial = checked(assess(api, revision, max_subtotal_paise=price * 2))
    assert initial["passed"] is True
    assert initial["cart"] == first
    same = checked(
        assess(
            api,
            revision,
            max_subtotal_paise=price * 2,
            expected_snapshot_hash=initial["snapshot_hash"],
        )
    )
    assert same["snapshot_changed"] is False
    assert same["passed"] is True
    capped = checked(assess(api, revision, max_subtotal_paise=price * 2 - 1))
    assert capped["passed"] is False
    assert "SUBTOTAL_BUDGET_EXCEEDED" in {issue["code"] for issue in capped["issues"]}
    with database.transaction() as session:
        session.add(ProfileAllergen(user_id=owners[0], allergen_id=allergen))
        session.flush()
    changed = checked(
        assess(
            api,
            revision,
            max_subtotal_paise=price * 2,
            expected_snapshot_hash=initial["snapshot_hash"],
        )
    )
    assert changed["snapshot_changed"] is True
    assert changed["passed"] is False
    assert changed["cart"]["has_blocked_items"] is True
    assert changed["cart"]["revision"] == revision
    item_id = first["items"][0]["item_id"]
    assert_error(update(api, item_id, revision, 3), 422, "cart_item_ineligible")
    reduced = checked(update(api, item_id, revision, 1))
    assert reduced["has_blocked_items"] is True
    assert checked(remove(api, item_id, reduced["revision"]))["items"] == []


def test_pg_http_authentication_and_input_rejection(live_cart_api):
    api = live_cart_api
    client, headers, _, _, dish_id, *_ = api
    assert_error(client.get(CART), 401, "authentication_failed")
    assert_error(
        client.post(
            ITEMS,
            headers=headers[0],
            json={"expected": EMPTY, "dish_id": dish_id, "quantity": True},
        ),
        422,
        "validation_error",
    )
    assert_error(
        client.post(
            ITEMS,
            headers=headers[0],
            json={
                "expected": EMPTY,
                "dish_id": dish_id,
                "quantity": 1,
                "unit_price_paise": 1,
            },
        ),
        422,
        "validation_error",
    )
    assert read(api)["revision"] == EMPTY
    assert checked(assess(api, EMPTY))["passed"] is False
    assert read(api)["revision"] == EMPTY
