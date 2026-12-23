"""Actual PostgreSQL checkout, owner isolation and concurrent retry verification."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text

from backend.app.core.exceptions import ApplicationError
from backend.app.models import (
    Cart,
    Dish,
    Order,
    OrderConfirmation,
    OrderEvent,
    OrderItem,
    Profile,
    Restaurant,
    User,
)
from backend.app.services import orders
from backend.app.services.availability import evaluate_restaurant_availability
from backend.app.services.cart import CartRevision, add_to_cart
from backend.scripts.verify_auth_database import ORDER_REVISION

NOW = datetime(2026, 12, 23, 13, 30, tzinfo=UTC)
POLICY = orders.OrderPolicy(
    evaluation_consent_enabled=True, high_value_threshold_paise=0
)


@pytest.fixture
def order_live(auth_test_database):
    database = auth_test_database
    owners = (uuid4(), uuid4())
    with database.transaction() as session:
        revision = session.scalar(
            text("SELECT version_num FROM public.alembic_version")
        )
        if revision != ORDER_REVISION:
            pytest.skip("The isolated order migration must be applied first.")
        rows = session.execute(
            select(Dish.id, Restaurant.open_hours, Restaurant.is_open)
            .join(Restaurant, Restaurant.id == Dish.restaurant_id)
            .where(
                Restaurant.city == "Bengaluru",
                Restaurant.is_open.is_(True),
                Dish.veg_type == "veg",
                Dish.allergen_metadata_status == "known",
            )
            .order_by(Dish.id)
        ).all()
        candidate = next(
            (
                row
                for row in rows
                if evaluate_restaurant_availability(
                    is_open=row.is_open, open_hours=row.open_hours, now=NOW
                ).is_open
            ),
            None,
        )
        assert candidate is not None
        for owner in owners:
            session.add(
                User(
                    id=owner,
                    email=f"order-integration-{owner.hex}@example.test",
                    password_hash="unused-synthetic-test-value",
                    is_evaluation=True,
                )
            )
        session.flush()
        session.add_all(
            Profile(user_id=owner, diet="veg", city="Bengaluru") for owner in owners
        )
    try:
        yield database, owners, candidate.id
    finally:
        # Only these generated identities, on the verified isolated database.
        # Explicit dependency order is required by restrictive history FKs.
        with database.transaction() as session:
            ids = select(Order.id).where(Order.user_id.in_(owners))
            session.execute(delete(OrderEvent).where(OrderEvent.order_id.in_(ids)))
            session.execute(delete(OrderItem).where(OrderItem.order_id.in_(ids)))
            session.execute(delete(Order).where(Order.user_id.in_(owners)))
            session.execute(
                delete(OrderConfirmation).where(OrderConfirmation.user_id.in_(owners))
            )
            session.execute(delete(User).where(User.id.in_(owners)))


def call(db, fn, *, user=0, now=NOW, **fields):
    database, owners, _ = db
    with database.session() as session:
        return fn(session, user_id=owners[user], now=now, policy=POLICY, **fields)


def prepared(db):
    database, owners, dish = db
    with database.session() as session:
        cart = add_to_cart(
            session,
            user_id=owners[0],
            expected=CartRevision(None, 0),
            dish_id=dish,
            now=NOW,
        )
    with database.transaction() as session:
        session.get(Cart, cart.revision.cart_id).created_at = NOW
    quote = call(db, orders.preview_order, expected=cart.revision)
    fields = {
        key: quote[key] for key in ("confirmation_id", "quote_hash", "total_paise")
    }
    call(
        db,
        orders.approve_order,
        **fields,
        stage="first",
        confirmed=True,
        evaluation_acknowledged=True,
        now=NOW + timedelta(seconds=1),
    )
    call(
        db,
        orders.approve_order,
        **fields,
        stage="additional",
        confirmed=True,
        evaluation_acknowledged=True,
        now=NOW + timedelta(seconds=2),
    )
    return fields


def test_pg_concurrent_idempotent_checkout(order_live):
    db = order_live
    fields = prepared(db)

    def worker():
        return call(
            db,
            orders.place_order,
            **fields,
            idempotency_key="same-retry",
            now=NOW + timedelta(seconds=3),
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: worker(), range(3)))
    assert len({result["id"] for result in results}) == 1
    order_id = results[0]["id"]
    database, owners, _ = db
    with database.session() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(Order)
                .where(Order.user_id == owners[0])
            )
            == 1
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(OrderItem)
                .where(OrderItem.order_id == order_id)
            )
            == 1
        )
    with pytest.raises(ApplicationError) as exc:
        call(db, orders.track_order, user=1, order_id=order_id)
    assert exc.value.code == "order_not_found"
    tracked = call(
        db, orders.track_order, order_id=order_id, now=NOW + timedelta(hours=2)
    )
    assert tracked["status"] == "delivered"
    assert len(tracked["events"]) == 5


def test_pg_different_keys_cannot_replay_confirmation(order_live):
    db = order_live
    fields = prepared(db)

    def worker(key):
        try:
            result = call(
                db,
                orders.place_order,
                **fields,
                idempotency_key=key,
                now=NOW + timedelta(seconds=3),
            )
            return ("placed", result["id"])
        except ApplicationError as exc:
            return (exc.code, None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, ("first", "second")))
    assert sorted(item[0] for item in results) == ["confirmation_consumed", "placed"]
    database, owners, _ = db
    with database.session() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(Order)
                .where(Order.user_id == owners[0])
            )
            == 1
        )
