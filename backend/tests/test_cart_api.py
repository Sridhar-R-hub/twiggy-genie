"""Authenticated HTTP contract tests using real local cart service persistence."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.models import Dish, Profile, User
from backend.app.security.tokens import create_access_token
from backend.app.services import cart as cart_service
from backend.tests.test_cart_service import NOW, counts
from backend.tests.test_cart_service import cart_service_db as cart_service_db

EMPTY = {"cart_id": None, "version": 0}
CART = "/api/cart"
ITEMS = f"{CART}/items"
REVALIDATE = f"{CART}/revalidate"


@pytest.fixture
def cart_client(cart_service_db, monkeypatch):
    factory, owners, _ = cart_service_db
    monkeypatch.setattr(cart_service, "current_utc_time", lambda: NOW)
    settings = Settings(
        _env_file=None,
        app_env="testing",
        jwt_secret_key="cart-api-tests-only-" + "a" * 48,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.db = SimpleNamespace(session_factory=factory)
        headers = [
            {"Authorization": f"Bearer {create_access_token(owner, settings)}"}
            for owner in owners
        ]
        try:
            yield client, headers
        finally:
            app.state.db = None


def read(api, owner=0):
    client, headers = api
    response = client.get(CART, headers=headers[owner])
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def add(api, *, expected=EMPTY, dish_id="D0001", quantity=1, owner=0):
    client, headers = api
    return client.post(
        ITEMS,
        json={"expected": expected, "dish_id": dish_id, "quantity": quantity},
        headers=headers[owner],
    )


def patch(api, item_id, revision, quantity, owner=0):
    client, headers = api
    return client.patch(
        f"{ITEMS}/{item_id}",
        json={"expected": revision, "quantity": quantity},
        headers=headers[owner],
    )


def remove(api, item_id, revision, owner=0):
    client, headers = api
    return client.delete(f"{ITEMS}/{item_id}", params=revision, headers=headers[owner])


def assess(api, revision, owner=0, **extra):
    client, headers = api
    return client.post(
        REVALIDATE, json={"expected": revision, **extra}, headers=headers[owner]
    )


def success(response):
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


@pytest.mark.parametrize(
    "method,path,kwargs",
    [
        ("GET", CART, {}),
        (
            "POST",
            ITEMS,
            {"json": {"expected": EMPTY, "dish_id": "D0001", "quantity": 1}},
        ),
        ("PATCH", f"{ITEMS}/{uuid4()}", {"json": {"expected": EMPTY, "quantity": 1}}),
        (
            "DELETE",
            f"{ITEMS}/{uuid4()}",
            {"params": {"cart_id": str(uuid4()), "version": 1}},
        ),
        ("POST", REVALIDATE, {"json": {"expected": EMPTY}}),
    ],
)
def test_cart_routes_require_authentication(cart_client, method, path, kwargs):
    client, _ = cart_client
    for headers in ({}, {"Authorization": "Bearer invalid-token"}):
        error(
            client.request(method, path, headers=headers, **kwargs),
            401,
            "authentication_failed",
        )


def test_inactive_identity_rejected(cart_client, cart_service_db):
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        session.get(User, owners[0]).is_active = False
    client, headers = cart_client
    error(client.get(CART, headers=headers[0]), 401, "authentication_failed")
    assert counts(cart_service_db) == (0, 0)


def test_complete_cart_lifecycle(cart_client, cart_service_db):
    assert read(cart_client)["revision"] == EMPTY
    assert counts(cart_service_db) == (0, 0)
    first = success(add(cart_client, quantity=2))
    revision = first["revision"]
    assert revision["version"] == 1
    assert first["subtotal_paise"] == 24690
    assert first["total_quantity"] == 2
    assert first["over_default_budget"] is True
    line = first["items"][0]
    item_id = line["item_id"]
    assert line["unit_price_paise"] == 12345
    assert line["line_subtotal_paise"] == 24690
    assert line["eligible"] is True
    assert line["allergens"] == []
    assert set(first) == {
        "revision",
        "items",
        "delivery_city",
        "default_budget_paise",
        "subtotal_paise",
        "over_default_budget",
        "total_quantity",
        "has_blocked_items",
        "issues",
    }
    assert set(line) == {
        "item_id",
        "dish_id",
        "dish_name",
        "restaurant_id",
        "restaurant_name",
        "quantity",
        "unit_price_paise",
        "line_subtotal_paise",
        "issues",
        "eligible",
        "veg_type",
        "jain_friendly",
        "allergens",
        "allergen_metadata_status",
    }
    assert read(cart_client) == first
    merged = success(add(cart_client, expected=revision, quantity=1))
    assert merged["revision"]["version"] == 2
    assert merged["items"][0]["item_id"] == item_id
    assert merged["subtotal_paise"] == 37035
    changed = success(patch(cart_client, item_id, merged["revision"], 1))
    assert changed["revision"]["version"] == 3
    assert changed["items"][0]["item_id"] == item_id
    assert changed["subtotal_paise"] == 12345
    same = success(patch(cart_client, item_id, changed["revision"], 1))
    assert same == changed
    cleared = success(remove(cart_client, item_id, changed["revision"]))
    assert cleared["revision"]["version"] == 4
    assert cleared["revision"]["cart_id"] == revision["cart_id"]
    assert cleared["items"] == []
    assert cleared["subtotal_paise"] == 0
    assert read(cart_client) == cleared
    assert counts(cart_service_db) == (1, 0)
    readded = success(add(cart_client, expected=cleared["revision"]))
    assert readded["items"][0]["item_id"] != item_id


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"dish_id": "D0001", "quantity": 1},
        {"expected": EMPTY, "dish_id": "D0001"},
        {"expected": EMPTY, "dish_id": " D0001", "quantity": 1},
        {"expected": EMPTY, "dish_id": "", "quantity": 1},
        *[
            {"expected": EMPTY, "dish_id": "D0001", "quantity": quantity}
            for quantity in (0, -1, 100, True, 1.0, "1", None)
        ],
        *[
            {"expected": revision, "dish_id": "D0001", "quantity": 1}
            for revision in (
                {"cart_id": None, "version": 1},
                {"cart_id": str(uuid4()), "version": 0},
                {"cart_id": None, "version": True},
                {"cart_id": None, "version": "0"},
                {"cart_id": None, "version": 2**63},
                {"version": 0},
                {"cart_id": "invalid", "version": 1},
                {**EMPTY, "user_id": str(uuid4())},
            )
        ],
        *[
            {"expected": EMPTY, "dish_id": "D0001", "quantity": 1, field: value}
            for field, value in (
                ("unit_price_paise", 1),
                ("user_id", str(uuid4())),
                ("now", "2026-12-23T13:30:00Z"),
                ("diet", "nonveg"),
                ("allergens", []),
                ("city", "Mumbai"),
            )
        ],
    ],
)
def test_invalid_add_never_writes(cart_client, cart_service_db, payload):
    client, headers = cart_client
    error(client.post(ITEMS, json=payload, headers=headers[0]), 422, "validation_error")
    assert counts(cart_service_db) == (0, 0)


@pytest.mark.parametrize(
    "dish_id", ["D0003", "D0004", "D0005", "D0007", "D0008", "D0009", "D0010"]
)
def test_guardian_blocks_first_add(cart_client, cart_service_db, dish_id):
    error(add(cart_client, dish_id=dish_id), 422, "cart_item_ineligible")
    assert counts(cart_service_db) == (0, 0)


def test_unknown_dish_not_found(cart_client, cart_service_db):
    error(add(cart_client, dish_id="missing"), 404, "dish_not_found")
    assert counts(cart_service_db) == (0, 0)


def test_stale_revisions_and_foreign_items(cart_client):
    first = success(add(cart_client))
    second = success(add(cart_client, owner=1))
    item_id = first["items"][0]["item_id"]
    own_revision = second["revision"]
    foreign = patch(cart_client, item_id, own_revision, 3, owner=1)
    missing = patch(cart_client, uuid4(), own_revision, 3, owner=1)
    error(foreign, 404, "cart_item_not_found")
    assert foreign.json() == missing.json()
    error(
        remove(cart_client, item_id, own_revision, owner=1), 404, "cart_item_not_found"
    )
    error(
        patch(cart_client, item_id, first["revision"], 3, owner=1),
        409,
        "cart_version_conflict",
    )
    error(add(cart_client), 409, "cart_version_conflict")
    error(assess(cart_client, EMPTY), 409, "cart_version_conflict")
    error(assess(cart_client, first["revision"], owner=1), 409, "cart_version_conflict")
    assert read(cart_client) == first
    assert read(cart_client, 1) == second


@pytest.mark.parametrize("quantity", [0, 100, True, "2", 2.0, None])
def test_patch_requires_strict_quantity(cart_client, quantity):
    first = success(add(cart_client))
    error(
        patch(cart_client, first["items"][0]["item_id"], first["revision"], quantity),
        422,
        "validation_error",
    )
    assert read(cart_client) == first


@pytest.mark.parametrize(
    "variant", ["missing", "zero", "float", "unknown", "duplicate", "stale"]
)
def test_delete_preconditions(cart_client, variant):
    first = success(add(cart_client))
    path = f"{ITEMS}/{first['items'][0]['item_id']}"
    client, headers = cart_client
    revision = first["revision"]
    params = {
        "missing": {"cart_id": revision["cart_id"]},
        "zero": {**revision, "version": 0},
        "float": {**revision, "version": "1.0"},
        "unknown": {**revision, "user_id": str(uuid4())},
        "duplicate": [
            ("cart_id", revision["cart_id"]),
            ("version", "1"),
            ("version", "1"),
        ],
        "stale": {**revision, "version": 2},
    }[variant]
    response = client.delete(path, params=params, headers=headers[0])
    status = 409 if variant == "stale" else 422
    code = {
        "stale": "cart_version_conflict",
        "duplicate": "invalid_cart_precondition",
    }.get(variant, "validation_error")
    error(response, status, code)
    assert read(cart_client) == first


def test_revalidation_budget_and_changed_price(cart_client, cart_service_db):
    first = success(add(cart_client, quantity=2))
    rev = first["revision"]
    initial = success(assess(cart_client, rev))
    assert initial["passed"] is True
    assert initial["snapshot_changed"] is None
    assert initial["cart"] == first
    assert len(initial["snapshot_hash"]) == 64
    assert initial["cart"]["over_default_budget"] is True
    matched = success(
        assess(cart_client, rev, expected_snapshot_hash=initial["snapshot_hash"])
    )
    assert matched["passed"] is True
    assert matched["snapshot_changed"] is False
    capped = success(assess(cart_client, rev, max_subtotal_paise=24689))
    assert capped["passed"] is False
    assert "SUBTOTAL_BUDGET_EXCEEDED" in {issue["code"] for issue in capped["issues"]}
    factory, _, _ = cart_service_db
    with factory.begin() as session:
        session.get(Dish, "D0001").price_paise = 13000
    changed = success(
        assess(cart_client, rev, expected_snapshot_hash=initial["snapshot_hash"])
    )
    assert changed["snapshot_changed"] is True
    assert changed["passed"] is False
    assert changed["cart"]["subtotal_paise"] == 26000
    assert changed["cart"]["revision"] == rev
    assert counts(cart_service_db) == (1, 1)


@pytest.mark.parametrize(
    "extra",
    [
        {"max_subtotal_paise": -1},
        {"max_subtotal_paise": True},
        {"max_subtotal_paise": "1"},
        {"max_subtotal_paise": 1.0},
        {"expected_snapshot_hash": "x" * 64},
        {"expected_snapshot_hash": "a" * 63},
        {"expected_snapshot_hash": "A" * 64},
        {"user_id": str(uuid4())},
    ],
)
def test_revalidation_strict_input(cart_client, cart_service_db, extra):
    error(assess(cart_client, EMPTY, **extra), 422, "validation_error")
    assert counts(cart_service_db) == (0, 0)


def test_empty_assessment_does_not_create_cart(cart_client, cart_service_db):
    result = success(assess(cart_client, EMPTY))
    assert result["passed"] is False
    assert "CART_EMPTY" in {issue["code"] for issue in result["issues"]}
    assert counts(cart_service_db) == (0, 0)


def test_changed_profile_blocks_increases_not_removals(cart_client, cart_service_db):
    first = success(add(cart_client, dish_id="D0006", quantity=2))
    item_id = first["items"][0]["item_id"]
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        session.get(Profile, owners[0]).diet = "jain"
    blocked = read(cart_client)
    assert blocked["revision"] == first["revision"]
    assert blocked["has_blocked_items"] is True
    assert blocked["items"][0]["eligible"] is False
    assert success(assess(cart_client, blocked["revision"]))["passed"] is False
    error(
        patch(cart_client, item_id, blocked["revision"], 3), 422, "cart_item_ineligible"
    )
    reduced = success(patch(cart_client, item_id, blocked["revision"], 1))
    assert reduced["has_blocked_items"] is True
    assert success(remove(cart_client, item_id, reduced["revision"]))["items"] == []


def test_openapi_cart_contract(cart_client):
    client, _ = cart_client
    spec = client.get("/openapi.json").json()
    for path, methods in (
        (CART, ("get",)),
        (ITEMS, ("post",)),
        (f"{ITEMS}/{{item_id}}", ("patch", "delete")),
        (REVALIDATE, ("post",)),
    ):
        for method in methods:
            assert spec["paths"][path][method]["security"] == [{"BearerAuth": []}]
