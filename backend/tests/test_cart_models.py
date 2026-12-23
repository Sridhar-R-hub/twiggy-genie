"""Versioned cart persistence constraints and offline migration checks."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.schema import CreateIndex, CreateTable

from backend.app.models import Cart, CartItem, User


@pytest.fixture
def cart_db(auth_client):
    """Real SQLite cart constraints, with minimal catalog fixture tables."""
    _, factory = auth_client
    engine = factory.kw["bind"]
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE dishes (id TEXT PRIMARY KEY)")
        connection.exec_driver_sql(
            "INSERT INTO dishes (id) VALUES ('D0001'), ('D0002')"
        )
    Cart.metadata.create_all(engine, tables=[Cart.__table__, CartItem.__table__])
    owners = [uuid4(), uuid4()]
    with factory.begin() as session:
        session.add_all(
            User(
                id=owner,
                email=f"{owner.hex}@example.test",
                password_hash="test-only",
            )
            for owner in owners
        )
    return factory, owners


def create_cart(factory, owner, **fields):
    with factory.begin() as session:
        cart = Cart(user_id=owner, **fields)
        session.add(cart)
        session.flush()
        return cart.id


@contextmanager
def expect_foreign_key_violation() -> Iterator[None]:
    """Require a real SQLite FK rejection on supported Python/SQLite builds."""
    # Some SQLite builds map the FK error to OperationalError instead of
    # IntegrityError. Do not accept unrelated DB failures as constraint proof.
    with pytest.raises((IntegrityError, OperationalError)) as rejection:
        yield
    assert str(rejection.value.orig) == "FOREIGN KEY constraint failed"


def test_cart_postgresql_ddl():
    for model in (Cart, CartItem):
        ddl = str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))
        assert "PRIMARY KEY" in ddl
        assert "UUID" in ddl
        for index in model.__table__.indexes:
            compiled = str(CreateIndex(index).compile(dialect=postgresql.dialect()))
            assert index.name in compiled
    index = next(
        index
        for index in Cart.__table__.indexes
        if index.name == "uq_carts_one_active_per_user"
    )
    ddl = str(CreateIndex(index).compile(dialect=postgresql.dialect()))
    assert "UNIQUE INDEX" in ddl
    assert "WHERE status = 'active'" in ddl
    assert "price_paise" not in CartItem.__table__.columns


def test_cart_single_active_per_owner(cart_db):
    factory, owners = cart_db
    first = create_cart(factory, owners[0])
    second = create_cart(factory, owners[1])
    assert first != second
    with pytest.raises(IntegrityError):
        create_cart(factory, owners[0])
    with factory.begin() as session:
        cart = session.get(Cart, first)
        assert cart.version == 1
        assert cart.status == "active"
        cart.status = "abandoned"
        # SQLite stores server timestamps without tzinfo; use a later clock.
        cart.closed_at = datetime.now(UTC) + timedelta(minutes=1)
    assert create_cart(factory, owners[0]) != first


@pytest.mark.parametrize(
    "fields",
    [
        {"version": 0},
        {"version": -1},
        {"status": "invalid"},
        {"status": "checked_out"},
        {"closed_at": datetime(2020, 1, 1, tzinfo=UTC)},
        {
            "status": "abandoned",
            "closed_at": datetime(2020, 1, 1, tzinfo=UTC),
        },
    ],
)
def test_invalid_cart_state_rejected(cart_db, fields):
    factory, owners = cart_db
    with pytest.raises(IntegrityError):
        create_cart(factory, owners[0], **fields)


def test_missing_cart_owner_rejected(cart_db):
    factory, _ = cart_db
    with expect_foreign_key_violation():
        create_cart(factory, uuid4())


@pytest.mark.parametrize("quantity", [0, -1, 100, 10_000])
def test_invalid_quantity_rejected(cart_db, quantity):
    factory, owners = cart_db
    cart_id = create_cart(factory, owners[0])
    with pytest.raises(IntegrityError), factory.begin() as session:
        session.add(CartItem(cart_id=cart_id, dish_id="D0001", quantity=quantity))


def test_unique_dish_lines(cart_db):
    factory, owners = cart_db
    first = create_cart(factory, owners[0])
    second = create_cart(factory, owners[1])
    with factory.begin() as session:
        session.add_all(
            [
                CartItem(cart_id=first, dish_id="D0001", quantity=1),
                CartItem(cart_id=first, dish_id="D0002", quantity=99),
                CartItem(cart_id=second, dish_id="D0001", quantity=5),
            ]
        )
    with pytest.raises(IntegrityError), factory.begin() as session:
        session.add(CartItem(cart_id=first, dish_id="D0001", quantity=2))


def test_cart_item_references_must_exist(cart_db):
    factory, owners = cart_db
    cart_id = create_cart(factory, owners[0])
    for fields in (
        {"cart_id": uuid4(), "dish_id": "D0001"},
        {"cart_id": cart_id, "dish_id": "D9999"},
    ):
        with expect_foreign_key_violation(), factory.begin() as session:
            session.add(CartItem(quantity=1, **fields))


def test_cart_deletion_cascades_and_preserves_catalog(cart_db):
    factory, owners = cart_db
    cart_id = create_cart(factory, owners[0])
    with factory.begin() as session:
        session.add(CartItem(cart_id=cart_id, dish_id="D0001", quantity=1))
    with expect_foreign_key_violation(), factory.begin() as session:
        session.connection().exec_driver_sql("DELETE FROM dishes WHERE id = 'D0001'")
    with factory.begin() as session:
        session.execute(delete(User).where(User.id == owners[0]))
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(Cart)) == 0
        assert session.scalar(select(func.count()).select_from(CartItem)) == 0
        assert (
            session.connection()
            .exec_driver_sql("SELECT COUNT(*) FROM dishes")
            .scalar_one()
            == 2
        )


def test_additive_offline_migration():
    root = Path(__file__).resolve().parents[2]
    output = StringIO()
    config = Config(str(root / "alembic.ini"), output_buffer=output)
    config.set_main_option("script_location", str(root / "backend" / "alembic"))
    command.upgrade(config, "a6b0f3d9c2e1:b7e4f2a19c60", sql=True)
    sql = output.getvalue()
    assert sql.count("CREATE TABLE ") == 2
    assert "CREATE TABLE carts (" in sql
    assert "CREATE TABLE cart_items (" in sql
    assert "uq_carts_one_active_per_user" in sql
    assert "uq_cart_items_cart_id_dish_id" in sql
    assert "DROP TABLE" not in sql
    assert "ALTER TABLE" not in sql
    assert "b7e4f2a19c60" in sql
