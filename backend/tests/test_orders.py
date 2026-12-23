"""Order service and HTTP contracts with isolated local persistence."""

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.app.core.config import Settings
from backend.app.core.exceptions import ApplicationError
from backend.app.main import create_app
from backend.app.models import (
    Address,
    Cart,
    Dish,
    DishAllergen,
    Order,
    OrderConfirmation,
    OrderEvent,
    OrderItem,
    Profile,
    User,
)
from backend.app.security.passwords import hash_password
from backend.app.security.tokens import create_access_token
from backend.app.services import orders
from backend.app.services.cart import CartRevision
from backend.tests.test_cart_service import NOW, add
from backend.tests.test_cart_service import cart_service_db as cart_service_db

PASSWORD = "local-test-checkout-password"
APPROVAL_TIME = NOW + timedelta(seconds=10)
PLACE_TIME = NOW + timedelta(seconds=20)
EVAL_POLICY = orders.OrderPolicy(evaluation_consent_enabled=True)


@pytest.fixture
def order_service_db(cart_service_db):
    factory, owners, _ = cart_service_db
    engine = factory.kw["bind"]
    Order.metadata.create_all(
        engine,
        tables=[
            OrderConfirmation.__table__,
            Order.__table__,
            OrderItem.__table__,
            OrderEvent.__table__,
        ],
    )
    with factory.begin() as session:
        hashed = hash_password(PASSWORD)
        for owner in owners:
            session.get(User, owner).password_hash = hashed
            session.add(
                Address(
                    user_id=owner,
                    address="Synthetic test address",
                    city="Bengaluru",
                    latitude=12.97,
                    longitude=77.59,
                    is_default=True,
                )
            )
    return cart_service_db


def execute(db, service, *, owner=0, now=NOW, **kwargs):
    factory, owners, _ = db
    with factory() as session:
        return service(session, user_id=owners[owner], now=now, **kwargs)


def prepare(db, *, owner=0, quantity=1, **kwargs):
    cart = add(db, owner=owner, quantity=quantity)
    # Set the test cart's creation time to the deterministic simulated clock.
    factory, _, _ = db
    with factory.begin() as session:
        session.get(Cart, cart.revision.cart_id).created_at = NOW
    return execute(
        db, orders.preview_order, owner=owner, expected=cart.revision, **kwargs
    )


def reference(quote):
    return {
        "confirmation_id": quote["confirmation_id"],
        "quote_hash": quote["quote_hash"],
        "total_paise": quote["total_paise"],
    }


def approve(db, quote, *, stage="first", owner=0, now=APPROVAL_TIME, **kwargs):
    values = dict(password=PASSWORD, confirmed=True, stage=stage)
    values.update(kwargs)
    return execute(
        db, orders.approve_order, owner=owner, now=now, **reference(quote), **values
    )


def place(db, quote, *, owner=0, key="retry-1", now=PLACE_TIME, **kwargs):
    return execute(
        db,
        orders.place_order,
        owner=owner,
        now=now,
        **reference(quote),
        idempotency_key=key,
        **kwargs,
    )


def counts(db):
    factory, _, _ = db
    with factory() as session:
        return tuple(
            session.scalar(select(func.count()).select_from(model))
            for model in (OrderConfirmation, Order, OrderItem, OrderEvent)
        )


def test_preview_requires_explicit_approval_and_exact_total(order_service_db):
    db = order_service_db
    quote = prepare(db)
    assert quote["subtotal_paise"] == 12345
    assert quote["delivery_fee_paise"] == 3000
    assert quote["total_paise"] == 15345
    assert quote["approved_at"] is None
    assert counts(db) == (1, 0, 0, 0)
    with pytest.raises(ApplicationError) as exc:
        place(db, quote)
    assert exc.value.code == "confirmation_required"
    altered = quote | {"total_paise": quote["total_paise"] - 1}
    with pytest.raises(ApplicationError) as exc:
        approve(db, altered)
    assert exc.value.code == "quote_mismatch"
    with pytest.raises(ApplicationError) as exc:
        approve(db, quote, password="wrong")
    assert exc.value.code == "approval_authentication_failed"
    with pytest.raises(ApplicationError) as exc:
        approve(db, quote, confirmed=False)
    assert exc.value.code == "explicit_approval_required"
    assert counts(db) == (1, 0, 0, 0)


def test_atomic_checkout_and_idempotent_retry(order_service_db):
    db = order_service_db
    quote = prepare(db)
    approve(db, quote)
    result = place(db, quote)
    assert result["status"] == "placed"
    assert result["total_paise"] == quote["total_paise"]
    assert counts(db) == (1, 1, 1, 1)
    assert place(db, quote) == result
    with pytest.raises(ApplicationError) as exc:
        place(db, quote, key="different")
    assert exc.value.code == "confirmation_consumed"
    with pytest.raises(ApplicationError) as exc:
        place(db, quote | {"total_paise": 1})
    assert exc.value.code == "idempotency_conflict"
    factory, _, _ = db
    with factory() as session:
        cart = session.get(Cart, result["cart_id"])
        assert cart.status == "checked_out"
        assert session.get(OrderConfirmation, quote["confirmation_id"]).consumed_at
    assert counts(db) == (1, 1, 1, 1)


@pytest.mark.parametrize("change", ["price", "allergens", "address", "diet", "cart"])
def test_approved_quote_revalidated_before_placement(order_service_db, change):
    db = order_service_db
    quote = prepare(db)
    approve(db, quote)
    factory, owners, _ = db
    with factory.begin() as session:
        if change == "price":
            session.get(Dish, "D0001").price_paise += 1
        elif change == "address":
            address = session.scalar(
                select(Address).where(Address.user_id == owners[0])
            )
            address.address = "Changed destination"
        elif change == "diet":
            session.get(Profile, owners[0]).diet = "jain"
        elif change == "allergens":
            session.add(DishAllergen(dish_id="D0001", allergen_id="peanut"))
        else:
            session.get(Cart, quote["cart_id"]).version += 1
    with pytest.raises(ApplicationError) as exc:
        place(db, quote)
    assert exc.value.code in {
        "quote_changed",
        "order_cart_ineligible",
        "cart_version_conflict",
    }
    assert counts(db) == (1, 0, 0, 0)
    with factory() as session:
        assert (
            session.get(OrderConfirmation, quote["confirmation_id"]).consumed_at is None
        )


def test_two_high_value_approvals_required(order_service_db):
    db = order_service_db
    quote = prepare(db, quantity=17)
    assert quote["requires_additional_approval"]
    with pytest.raises(ApplicationError):
        approve(db, quote, stage="additional")
    approve(db, quote)
    with pytest.raises(ApplicationError) as exc:
        place(db, quote)
    assert exc.value.code == "additional_approval_required"
    approve(db, quote, stage="additional", now=APPROVAL_TIME + timedelta(seconds=1))
    assert place(db, quote)["status"] == "placed"


def test_expiry_superseded_and_final_budget(order_service_db):
    db = order_service_db
    quote = prepare(db)
    with pytest.raises(ApplicationError) as exc:
        approve(db, quote, now=NOW + timedelta(seconds=300))
    assert exc.value.code == "confirmation_expired"
    expected = CartRevision(quote["cart_id"], quote["cart_version"])
    with pytest.raises(ApplicationError) as exc:
        execute(db, orders.preview_order, expected=expected, max_total_paise=12345)
    assert exc.value.code == "order_budget_exceeded"
    replacement = execute(
        db, orders.preview_order, expected=expected, now=NOW + timedelta(seconds=1)
    )
    assert replacement["confirmation_id"] != quote["confirmation_id"]
    with pytest.raises(ApplicationError) as exc:
        approve(db, quote)
    assert exc.value.code == "confirmation_invalidated"


def test_foreign_confirmation_and_tracking_rejected(order_service_db):
    db = order_service_db
    quote = prepare(db)
    with pytest.raises(ApplicationError) as exc:
        approve(db, quote, owner=1)
    assert exc.value.code == "confirmation_not_found"
    approve(db, quote)
    result = place(db, quote)
    for service in (orders.track_order, orders.cancel_order):
        with pytest.raises(ApplicationError) as exc:
            execute(db, service, owner=1, order_id=result["id"])
        assert exc.value.code == "order_not_found"
    assert execute(db, orders.list_orders, owner=1) == []


def test_persistent_simulation_and_cancellation(order_service_db):
    db = order_service_db
    quote = prepare(db)
    approve(db, quote)
    purchase = place(db, quote)
    at = PLACE_TIME + timedelta(minutes=1)
    accepted = execute(db, orders.track_order, order_id=purchase["id"], now=at)
    assert accepted["status"] == "accepted"
    assert len(accepted["events"]) == 2
    cancelled = execute(db, orders.cancel_order, order_id=purchase["id"], now=at)
    assert cancelled["status"] == "cancelled"
    later = execute(
        db, orders.track_order, order_id=purchase["id"], now=at + timedelta(hours=1)
    )
    assert later == cancelled
    assert (
        execute(db, orders.cancel_order, order_id=purchase["id"], now=at) == cancelled
    )


def test_simulator_catches_up_and_rejects_late_cancel(order_service_db):
    db = order_service_db
    quote = prepare(db)
    approve(db, quote)
    purchase = place(db, quote)
    late = PLACE_TIME + timedelta(hours=2)
    with pytest.raises(ApplicationError) as exc:
        execute(db, orders.cancel_order, order_id=purchase["id"], now=late)
    assert exc.value.code == "order_not_cancellable"
    tracked = execute(db, orders.track_order, order_id=purchase["id"], now=late)
    assert tracked["status"] == "delivered"
    assert [event["new_status"] for event in tracked["events"]] == [
        "placed",
        "accepted",
        "preparing",
        "out_for_delivery",
        "delivered",
    ]
    assert len(tracked["events"]) == 5
    assert execute(db, orders.track_order, order_id=purchase["id"], now=late) == tracked


def test_evaluation_consent_is_opt_in_and_scoped(order_service_db):
    db = order_service_db
    factory, owners, _ = db
    with factory.begin() as session:
        session.get(User, owners[0]).is_evaluation = True
        address = session.scalar(select(Address).where(Address.user_id == owners[0]))
        session.delete(address)
    quote = prepare(db, policy=EVAL_POLICY)
    assert quote["destination"]["evaluation_city_only"]
    with pytest.raises(ApplicationError) as exc:
        approve(db, quote, password=None, evaluation_acknowledged=True)
    assert exc.value.code == "evaluation_consent_disabled"
    approve(db, quote, password=None, evaluation_acknowledged=True, policy=EVAL_POLICY)
    assert place(db, quote, policy=EVAL_POLICY)["simulated"]
    regular_quote = prepare(db, owner=1)
    with pytest.raises(ApplicationError) as exc:
        approve(
            db,
            regular_quote,
            owner=1,
            password=None,
            evaluation_acknowledged=True,
            policy=EVAL_POLICY,
        )
    assert exc.value.code == "approval_authentication_failed"


def test_order_atomic_rollback_on_item_failure(order_service_db, monkeypatch):
    db = order_service_db
    quote = prepare(db)
    approve(db, quote)
    original = orders.OrderItem

    def fail(**_):
        raise RuntimeError("injected item creation failure")

    monkeypatch.setattr(orders, "OrderItem", fail)
    with pytest.raises(RuntimeError, match="injected"):
        place(db, quote)
    monkeypatch.setattr(orders, "OrderItem", original)
    assert counts(db) == (1, 0, 0, 0)
    factory, _, _ = db
    with factory() as session:
        assert session.get(Cart, quote["cart_id"]).status == "active"
        assert (
            session.get(OrderConfirmation, quote["confirmation_id"]).consumed_at is None
        )
    assert place(db, quote)["status"] == "placed"


def test_http_order_flow_and_validation(order_service_db, monkeypatch):
    db = order_service_db
    factory, owners, _ = db
    quote = prepare(db)
    settings = Settings(_env_file=None, app_env="testing", jwt_secret_key="x" * 48)
    app = create_app(settings)
    monkeypatch.setattr(
        orders, "_now", lambda now: APPROVAL_TIME if now is None else now
    )
    with TestClient(app) as client:
        app.state.db = SimpleNamespace(session_factory=factory)
        try:
            headers = {
                "Authorization": f"Bearer {create_access_token(owners[0], settings)}"
            }
            assert client.get("/api/orders").status_code == 401
            response = client.post(
                "/api/orders/preview",
                json={
                    "expected": {
                        "cart_id": str(quote["cart_id"]),
                        "version": quote["cart_version"],
                    }
                },
                headers=headers,
            )
            assert response.status_code == 200, response.text
            assert response.json()["approved_at"] is None
            assert response.json()["confirmation_id"] != str(quote["confirmation_id"])
            payload = reference(response.json())
            assert (
                client.post("/api/orders", json=payload, headers=headers).status_code
                == 422
            )
            response = client.post(
                "/api/orders/approve",
                json=payload
                | {
                    "confirmed": True,
                    "stage": "first",
                    "password": PASSWORD,
                },
                headers=headers,
            )
            assert response.status_code == 200, response.text
            assert "password" not in response.json()
            assert response.headers["cache-control"] == "no-store"
            response = client.post(
                "/api/orders",
                json=payload
                | {
                    "idempotency_key": "http-order",
                },
                headers=headers,
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "placed"
            assert (
                client.get(f"/api/orders/{body['id']}", headers=headers).status_code
                == 200
            )
            assert (
                client.get(f"/api/orders/{uuid4()}", headers=headers).status_code == 404
            )
            events = client.get(f"/api/orders/{body['id']}/events", headers=headers)
            assert events.status_code == 200
            assert events.json()[0]["new_status"] == "placed"
            history = client.get("/api/orders", headers=headers)
            assert history.status_code == 200 and len(history.json()) == 1
            cancelled = client.post(f"/api/orders/{body['id']}/cancel", headers=headers)
            assert (
                cancelled.status_code == 200
                and cancelled.json()["status"] == "cancelled"
            )
        finally:
            app.state.db = None


def test_same_city_multi_restaurant_fee_and_budget(order_service_db):
    db = order_service_db
    first = add(db)
    second = add(db, expected=first.revision, dish_id="D0002")
    factory, _, _ = db
    with factory.begin() as session:
        session.get(Cart, second.revision.cart_id).created_at = NOW
    quote = execute(db, orders.preview_order, expected=second.revision)
    assert quote["subtotal_paise"] == 12345 + 9999
    assert quote["delivery_fee_paise"] == 6000
    assert quote["total_paise"] == 28344
    assert quote["over_default_budget"]
    assert len({item["restaurant_id"] for item in quote["items"]}) == 2
    approve(db, quote)
    purchase = place(db, quote)
    assert len(purchase["items"]) == 2
    assert sum(item["line_subtotal_paise"] for item in purchase["items"]) == 22344


@pytest.mark.parametrize(
    "fields",
    [
        {"expiry_seconds": 0},
        {"expiry_seconds": 901},
        {"high_value_threshold_paise": 200001},
        {"evaluation_consent_enabled": 1},
    ],
)
def test_invalid_order_policy(fields):
    with pytest.raises(ValueError):
        orders.OrderPolicy(**fields)


def test_regular_checkout_requires_address_and_enabled_simulation(order_service_db):
    db = order_service_db
    cart = add(db)
    factory, owners, _ = db
    with factory.begin() as session:
        address = session.scalar(select(Address).where(Address.user_id == owners[0]))
        session.delete(address)
    with pytest.raises(ApplicationError) as exc:
        execute(db, orders.preview_order, expected=cart.revision)
    assert exc.value.code == "delivery_address_required"
    with pytest.raises(ApplicationError) as exc:
        execute(
            db,
            orders.preview_order,
            expected=cart.revision,
            policy=orders.OrderPolicy(simulation_enabled=False),
        )
    assert exc.value.code == "order_simulation_disabled"
    assert counts(db) == (0, 0, 0, 0)
