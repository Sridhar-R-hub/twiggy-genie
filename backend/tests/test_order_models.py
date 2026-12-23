"""Offline migration and order persistence invariants; no network access."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, delete, event, insert, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.schema import CreateIndex, CreateTable

from backend.app.models import (
    Cart,
    Order,
    OrderConfirmation,
    OrderEvent,
    OrderItem,
    User,
)

REVISION = "c8f5a3d20b71"
PARENT = "b7e4f2a19c60"
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
APPROVED = NOW + timedelta(seconds=30)
PLACED = NOW + timedelta(seconds=60)
EXPIRES = NOW + timedelta(minutes=5)
MODELS = (OrderConfirmation, Order, OrderItem, OrderEvent)


@pytest.fixture
def order_db():
    """Use real SQLite constraints with only the required tables."""
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    try:
        User.metadata.create_all(
            engine,
            tables=[User.__table__, Cart.__table__]
            + [model.__table__ for model in MODELS],
        )
        owners = [uuid4(), uuid4()]
        carts = [uuid4(), uuid4()]
        old_cart = uuid4()
        with engine.begin() as connection:
            connection.execute(
                insert(User),
                [
                    dict(
                        id=owner,
                        email=f"{owner.hex}@example.test",
                        password_hash="test-only",
                    )
                    for owner in owners
                ],
            )
            connection.execute(
                insert(Cart),
                [
                    dict(id=cart, user_id=owner)
                    for cart, owner in zip(carts, owners, strict=True)
                ],
            )
            connection.execute(
                insert(Cart).values(
                    id=old_cart,
                    user_id=owners[0],
                    status="abandoned",
                    created_at=NOW,
                    closed_at=NOW,
                )
            )
        yield engine, owners, carts, old_cart
    finally:
        engine.dispose()


@contextmanager
def foreign_key_violation() -> Iterator[None]:
    with pytest.raises((IntegrityError, OperationalError)) as exc:
        yield
    assert str(exc.value.orig) == "FOREIGN KEY constraint failed"


def quote(owner, cart, **overrides):
    row = dict(
        id=uuid4(),
        user_id=owner,
        cart_id=cart,
        cart_version=1,
        cart_snapshot_hash=b"c" * 32,
        quote_hash=b"q" * 32,
        quote_snapshot={"destination": {"city": "Bengaluru"}},
        subtotal_paise=10_000,
        delivery_fee_paise=2_000,
        total_paise=12_000,
        requires_additional_approval=False,
        created_at=NOW,
        expires_at=EXPIRES,
        approved_at=None,
        additional_approved_at=None,
        consumed_at=None,
        invalidated_at=None,
    )
    row.update(overrides)
    return row


def order(confirmation, **overrides):
    fields = (
        "user_id",
        "cart_id",
        "cart_version",
        "quote_hash",
        "subtotal_paise",
        "delivery_fee_paise",
        "total_paise",
    )
    row = {field: confirmation[field] for field in fields}
    row.update(
        id=uuid4(),
        confirmation_id=confirmation["id"],
        idempotency_key="test-checkout",
        request_hash=b"r" * 32,
        destination_snapshot={"city": "Bengaluru"},
        created_at=PLACED,
        updated_at=PLACED,
        estimated_delivery_at=PLACED + timedelta(minutes=30),
    )
    row.update(overrides)
    return row


def line(order_id, **overrides):
    row = dict(
        id=uuid4(),
        order_id=order_id,
        dish_id="D0001",
        restaurant_id="R001",
        dish_name="Test dish",
        restaurant_name="Test restaurant",
        veg_type="veg",
        jain_friendly=True,
        allergen_metadata_status="known",
        allergens=[],
        quantity=2,
        unit_price_paise=5_000,
        line_subtotal_paise=10_000,
    )
    row.update(overrides)
    return row


def consumed_quote(owner, cart, **overrides):
    fields = dict(approved_at=APPROVED, consumed_at=PLACED)
    fields.update(overrides)
    return quote(owner, cart, **fields)


def seed_order(order_db):
    engine, owners, carts, _ = order_db
    confirmation = consumed_quote(owners[0], carts[0])
    purchase = order(confirmation)
    with engine.begin() as connection:
        connection.execute(insert(OrderConfirmation).values(**confirmation))
        connection.execute(insert(Order).values(**purchase))
    return purchase


@pytest.mark.parametrize("model", MODELS)
def test_postgresql_ddl(model):
    ddl = str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))
    assert "PRIMARY KEY" in ddl
    assert "UUID" in ddl
    assert "ON DELETE RESTRICT" in ddl
    for idx in model.__table__.indexes:
        assert idx.name in str(CreateIndex(idx).compile(dialect=postgresql.dialect()))


def test_persist_order_items_and_events(order_db):
    engine, _, _, _ = order_db
    purchase = seed_order(order_db)
    with engine.begin() as connection:
        connection.execute(insert(OrderItem).values(**line(purchase["id"])))
        connection.execute(
            insert(OrderEvent).values(
                order_id=purchase["id"],
                sequence=1,
                new_status="placed",
                occurred_at=PLACED,
            )
        )
        assert (
            connection.scalar(select(OrderItem.line_subtotal_paise))
            == purchase["subtotal_paise"]
        )
        assert connection.scalar(select(Order.status)) == "placed"
        assert connection.scalar(select(OrderEvent.new_status)) == "placed"


def test_quote_cannot_reference_another_users_cart(order_db):
    engine, owners, carts, _ = order_db
    with foreign_key_violation(), engine.begin() as connection:
        connection.execute(
            insert(OrderConfirmation).values(**quote(owners[0], carts[1]))
        )


@pytest.mark.parametrize(
    "fields",
    [
        {"cart_version": 0},
        {"cart_snapshot_hash": b"short"},
        {"quote_hash": b"short"},
        {"subtotal_paise": 0, "total_paise": 2_000},
        {"delivery_fee_paise": -1, "total_paise": 9_999},
        {"total_paise": 12_001},
        {"currency": "USD"},
        {"expires_at": NOW},
        {"approved_at": NOW - timedelta(seconds=1)},
        {"approved_at": EXPIRES},
        {"consumed_at": PLACED},
        {"approved_at": APPROVED, "consumed_at": EXPIRES},
        {"approved_at": APPROVED, "consumed_at": NOW},
        {
            "approved_at": APPROVED,
            "consumed_at": PLACED,
            "invalidated_at": PLACED,
        },
        {"invalidated_at": NOW - timedelta(seconds=1)},
        {"additional_approved_at": APPROVED},
        {
            "subtotal_paise": 200_001,
            "delivery_fee_paise": 0,
            "total_paise": 200_001,
        },
        {
            "requires_additional_approval": True,
            "approved_at": APPROVED,
            "consumed_at": PLACED,
        },
        {
            "requires_additional_approval": True,
            "approved_at": APPROVED,
            "additional_approved_at": NOW,
        },
        {
            "requires_additional_approval": True,
            "approved_at": APPROVED,
            "additional_approved_at": APPROVED,
        },
        {
            "requires_additional_approval": True,
            "approved_at": APPROVED,
            "additional_approved_at": EXPIRES,
        },
    ],
)
def test_invalid_confirmation_rejected(order_db, fields):
    engine, owners, carts, _ = order_db
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            insert(OrderConfirmation).values(**quote(owners[0], carts[0], **fields))
        )


def test_high_value_confirmation_accepts_two_approvals(order_db):
    engine, owners, carts, _ = order_db
    value = consumed_quote(
        owners[0],
        carts[0],
        subtotal_paise=200_001,
        delivery_fee_paise=0,
        total_paise=200_001,
        requires_additional_approval=True,
        additional_approved_at=APPROVED + timedelta(seconds=1),
    )
    with engine.begin() as connection:
        connection.execute(insert(OrderConfirmation).values(**value))
        connection.execute(insert(Order).values(**order(value)))


def test_threshold_is_strictly_above_2000_rupees(order_db):
    engine, owners, carts, _ = order_db
    value = consumed_quote(
        owners[0], carts[0], subtotal_paise=198_000, total_paise=200_000
    )
    with engine.begin() as connection:
        connection.execute(insert(OrderConfirmation).values(**value))
        connection.execute(insert(Order).values(**order(value)))


@pytest.mark.parametrize("approved_at", [None, APPROVED])
def test_unconsumed_quote_cannot_create_order(order_db, approved_at):
    engine, owners, carts, _ = order_db
    value = quote(owners[0], carts[0], approved_at=approved_at)
    with engine.begin() as connection:
        connection.execute(insert(OrderConfirmation).values(**value))
    with foreign_key_violation(), engine.begin() as connection:
        connection.execute(insert(Order).values(**order(value)))


@pytest.mark.parametrize(
    "field",
    ["user_id", "cart_id", "cart_version", "quote_hash", "amount", "created_at"],
)
def test_order_must_match_exact_consumed_quote(order_db, field):
    engine, owners, carts, _ = order_db
    value = consumed_quote(owners[0], carts[0])
    changed = {
        "user_id": {"user_id": owners[1]},
        "cart_id": {"cart_id": carts[1]},
        "cart_version": {"cart_version": 2},
        "quote_hash": {"quote_hash": b"x" * 32},
        "amount": {"subtotal_paise": 9_999, "total_paise": 11_999},
        "created_at": {"created_at": APPROVED},
    }[field]
    with engine.begin() as connection:
        connection.execute(insert(OrderConfirmation).values(**value))
    with foreign_key_violation(), engine.begin() as connection:
        connection.execute(insert(Order).values(**order(value, **changed)))


@pytest.mark.parametrize(
    "fields",
    [
        {"idempotency_key": ""},
        {"idempotency_key": " key "},
        {"idempotency_key": "x" * 129},
        {"request_hash": b"short"},
        {"status": "bogus"},
        {"estimated_delivery_at": APPROVED},
        {"updated_at": APPROVED},
    ],
)
def test_invalid_order_rejected(order_db, fields):
    engine, owners, carts, _ = order_db
    value = consumed_quote(owners[0], carts[0])
    with engine.begin() as connection:
        connection.execute(insert(OrderConfirmation).values(**value))
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(insert(Order).values(**order(value, **fields)))


def test_confirmation_and_cart_cannot_be_reused(order_db):
    engine, owners, carts, _ = order_db
    first = consumed_quote(owners[0], carts[0])
    second = consumed_quote(owners[0], carts[0])
    with engine.begin() as connection:
        connection.execute(insert(OrderConfirmation).values(**first))
        connection.execute(insert(OrderConfirmation).values(**second))
        connection.execute(insert(Order).values(**order(first)))
    for value in (first, second):
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                insert(Order).values(**order(value, idempotency_key="second-key"))
            )


def test_idempotency_key_is_unique_per_owner(order_db):
    engine, owners, carts, old_cart = order_db
    first = consumed_quote(owners[0], carts[0])
    second = consumed_quote(owners[1], carts[1])
    third = consumed_quote(owners[0], old_cart)
    with engine.begin() as connection:
        for value in (first, second, third):
            connection.execute(insert(OrderConfirmation).values(**value))
        for value in (first, second):
            connection.execute(insert(Order).values(**order(value)))
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(insert(Order).values(**order(third)))


@pytest.mark.parametrize(
    "fields",
    [
        {"quantity": 0},
        {"quantity": 100},
        {"unit_price_paise": -1, "line_subtotal_paise": -2},
        {"line_subtotal_paise": 9_999},
        {"dish_name": ""},
        {"restaurant_id": " "},
        {"veg_type": "invalid"},
        {"allergen_metadata_status": "invalid"},
        {"veg_type": "egg", "jain_friendly": True},
    ],
)
def test_invalid_snapshot_item_rejected(order_db, fields):
    engine, _, _, _ = order_db
    purchase = seed_order(order_db)
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(insert(OrderItem).values(**line(purchase["id"], **fields)))


def test_duplicate_dish_and_order_history_delete_rejected(order_db):
    engine, owners, carts, _ = order_db
    purchase = seed_order(order_db)
    with engine.begin() as connection:
        connection.execute(insert(OrderItem).values(**line(purchase["id"])))
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(insert(OrderItem).values(**line(purchase["id"])))
    for statement in (
        delete(Order).where(Order.id == purchase["id"]),
        delete(OrderConfirmation).where(
            OrderConfirmation.id == purchase["confirmation_id"]
        ),
        delete(Cart).where(Cart.id == carts[0]),
        delete(User).where(User.id == owners[0]),
    ):
        with foreign_key_violation(), engine.begin() as connection:
            connection.execute(statement)
    with foreign_key_violation(), engine.begin() as connection:
        connection.execute(
            update(OrderConfirmation)
            .where(OrderConfirmation.id == purchase["confirmation_id"])
            .values(consumed_at=None)
        )


@pytest.mark.parametrize(
    "sequence,previous,new",
    [
        (0, None, "placed"),
        (1, None, "accepted"),
        (1, "placed", "accepted"),
        (2, None, "placed"),
        (2, "placed", "delivered"),
        (2, "preparing", "cancelled"),
        (2, "delivered", "cancelled"),
        (2, "cancelled", "accepted"),
    ],
)
def test_invalid_event_transition_rejected(order_db, sequence, previous, new):
    engine, _, _, _ = order_db
    purchase = seed_order(order_db)
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            insert(OrderEvent).values(
                order_id=purchase["id"],
                sequence=sequence,
                previous_status=previous,
                new_status=new,
                occurred_at=PLACED,
            )
        )


def test_event_sequence_is_unique_and_ordered(order_db):
    engine, _, _, _ = order_db
    purchase = seed_order(order_db)
    transitions = [
        (None, "placed"),
        ("placed", "accepted"),
        ("accepted", "preparing"),
        ("preparing", "out_for_delivery"),
        ("out_for_delivery", "delivered"),
    ]
    with engine.begin() as connection:
        for sequence, (previous, new) in enumerate(transitions, start=1):
            connection.execute(
                insert(OrderEvent).values(
                    order_id=purchase["id"],
                    sequence=sequence,
                    previous_status=previous,
                    new_status=new,
                    occurred_at=PLACED + timedelta(minutes=sequence),
                )
            )
        assert connection.scalars(
            select(OrderEvent.new_status).order_by(OrderEvent.sequence)
        ).all() == [new for _, new in transitions]
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            insert(OrderEvent).values(
                order_id=purchase["id"],
                sequence=2,
                previous_status="placed",
                new_status="cancelled",
                occurred_at=PLACED,
            )
        )


def migration_config(output=None):
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"), output_buffer=output)
    config.set_main_option("script_location", str(root / "backend" / "alembic"))
    return config


def test_additive_offline_migration():
    output = StringIO()
    config = migration_config(output)
    script = ScriptDirectory.from_config(config)
    assert script.get_current_head() == REVISION
    assert script.get_revision(REVISION).down_revision == PARENT
    command.upgrade(config, f"{PARENT}:{REVISION}", sql=True)
    sql = output.getvalue()
    assert sql.count("CREATE TABLE ") == 4
    for model in MODELS:
        assert f"CREATE TABLE {model.__tablename__} (" in sql
    assert "ALTER TABLE carts ADD CONSTRAINT uq_carts_id_user_id" in sql
    assert "fk_orders_consumed_quote" in sql
    assert "uq_orders_user_idempotency" in sql
    assert "DROP TABLE" not in sql
    assert "DELETE FROM" not in sql
    assert "TRUNCATE" not in sql


def test_downgrade_requires_online_empty_tables(monkeypatch):
    module = (
        ScriptDirectory.from_config(migration_config()).get_revision(REVISION).module
    )
    operation = Mock()
    monkeypatch.setattr(module, "op", operation)
    context = Mock()
    context.is_offline_mode.return_value = True
    monkeypatch.setattr(module, "context", context)
    with pytest.raises(RuntimeError, match="online empty-table"):
        module.downgrade()
    operation.get_bind.assert_not_called()

    context.is_offline_mode.return_value = False
    connection = operation.get_bind.return_value
    connection.execute.return_value.scalar_one.return_value = True
    with pytest.raises(RuntimeError, match="records exist"):
        module.downgrade()
    operation.drop_table.assert_not_called()
    operation.drop_constraint.assert_not_called()

    connection.execute.return_value.scalar_one.return_value = False
    module.downgrade()
    assert [call.args[0] for call in operation.drop_table.call_args_list] == [
        "order_events",
        "order_items",
        "orders",
        "order_confirmations",
    ]
    operation.drop_constraint.assert_called_once_with(
        "uq_carts_id_user_id", "carts", type_="unique"
    )
