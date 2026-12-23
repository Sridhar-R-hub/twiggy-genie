"""Real PostgreSQL cart constraints; all synthetic rows are rolled back."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from backend.app.models import Cart, CartItem, Dish, User
from backend.scripts.verify_auth_database import CART_COMPATIBLE_REVISIONS


@pytest.fixture
def cart_connection(auth_test_database) -> Iterator[Connection]:
    """Use only the existing endpoint-guarded isolated test database."""
    with auth_test_database.engine.connect() as connection:
        transaction = connection.begin()
        try:
            revision = connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
            if revision not in CART_COMPATIBLE_REVISIONS:
                pytest.fail("Cart migration must be applied to the isolated branch.")
            yield connection
        finally:
            transaction.rollback()


def new_user(connection):
    owner = uuid4()
    connection.execute(
        insert(User).values(
            id=owner,
            email=f"cart-test-{owner.hex}@example.test",
            password_hash="unused-synthetic-test-value",
            is_evaluation=True,
        )
    )
    return owner


def new_cart(connection, owner, **fields):
    cart_id = uuid4()
    connection.execute(insert(Cart).values(id=cart_id, user_id=owner, **fields))
    return cart_id


def dish_id(connection):
    return connection.scalar(select(Dish.id).order_by(Dish.id).limit(1))


def add_line(connection, cart_id, dish, quantity=1):
    item_id = uuid4()
    connection.execute(
        insert(CartItem).values(
            id=item_id, cart_id=cart_id, dish_id=dish, quantity=quantity
        )
    )
    return item_id


@contextmanager
def reject(connection, sqlstate, constraint):
    """Check PostgreSQL's exact violation, with a savepoint for recovery."""
    with pytest.raises(IntegrityError) as error, connection.begin_nested():
        yield
    allowed = (sqlstate,) if isinstance(sqlstate, str) else sqlstate
    assert error.value.orig.sqlstate in allowed
    assert error.value.orig.diag.constraint_name == constraint


def test_pg_cart_initial_version_and_owner_uniqueness(cart_connection):
    conn = cart_connection
    user = new_user(conn)
    cart = new_cart(conn, user)
    row = conn.execute(select(Cart.status, Cart.version).where(Cart.id == cart)).one()
    assert tuple(row) == ("active", 1)
    with reject(conn, "23505", "uq_carts_one_active_per_user"):
        new_cart(conn, user)
    second = new_cart(conn, new_user(conn))
    assert second != cart
    conn.execute(
        update(Cart)
        .where(Cart.id == cart)
        .values(status="abandoned", closed_at=func.now())
    )
    assert new_cart(conn, user) != cart


@pytest.mark.parametrize(
    ("fields", "constraint"),
    [
        ({"version": 0}, "ck_carts_positive_version"),
        ({"status": "invalid"}, "ck_carts_valid_status"),
        ({"status": "checked_out"}, "ck_carts_valid_status_closure"),
    ],
)
def test_pg_cart_invalid_state(cart_connection, fields, constraint):
    owner = new_user(cart_connection)
    with reject(cart_connection, "23514", constraint):
        new_cart(cart_connection, owner, **fields)


def test_pg_cart_owner_fk(cart_connection):
    with reject(cart_connection, "23503", "fk_carts_user_id_users"):
        new_cart(cart_connection, uuid4())


@pytest.mark.parametrize("quantity", [0, -1, 100])
def test_pg_cart_invalid_quantity(cart_connection, quantity):
    conn = cart_connection
    cart = new_cart(conn, new_user(conn))
    with reject(conn, "23514", "ck_cart_items_valid_quantity"):
        add_line(conn, cart, dish_id(conn), quantity)


def test_pg_cart_unique_dish_and_foreign_keys(cart_connection):
    conn = cart_connection
    dish = dish_id(conn)
    cart = new_cart(conn, new_user(conn))
    add_line(conn, cart, dish)
    with reject(conn, "23505", "uq_cart_items_cart_id_dish_id"):
        add_line(conn, cart, dish)
    with reject(conn, "23503", "fk_cart_items_cart_id_carts"):
        add_line(conn, uuid4(), dish)
    with reject(conn, "23503", "fk_cart_items_dish_id_dishes"):
        add_line(conn, cart, f"missing-{uuid4()}")
    other_cart = new_cart(conn, new_user(conn))
    add_line(conn, other_cart, dish, 99)


def test_pg_cart_cascade_and_catalog_restrict(cart_connection):
    conn = cart_connection
    dish = dish_id(conn)
    owner = new_user(conn)
    cart = new_cart(conn, owner)
    line = add_line(conn, cart, dish)
    # PostgreSQL versions may report RESTRICT as 23001 (restrict_violation)
    # or 23503 (foreign_key_violation). Require the exact referenced FK.
    with reject(conn, ("23001", "23503"), "fk_cart_items_dish_id_dishes"):
        conn.execute(delete(Dish).where(Dish.id == dish))
    conn.execute(delete(User).where(User.id == owner))
    assert conn.scalar(select(Cart.id).where(Cart.id == cart)) is None
    assert conn.scalar(select(CartItem.id).where(CartItem.id == line)) is None
    assert conn.scalar(select(Dish.id).where(Dish.id == dish)) == dish
