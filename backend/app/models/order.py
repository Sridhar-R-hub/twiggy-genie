"""Order quotes, confirmed purchases, snapshots and persisted status events."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class OrderConfirmation(Base):
    """Server-generated quote and explicit, expiring approval state."""

    __tablename__ = "order_confirmations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_order_confirmations_user",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["cart_id", "user_id"],
            ["carts.id", "carts.user_id"],
            name="fk_order_confirmations_cart_owner",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "id",
            "user_id",
            "cart_id",
            "cart_version",
            "subtotal_paise",
            "delivery_fee_paise",
            "total_paise",
            "quote_hash",
            "consumed_at",
            name="uq_order_confirmations_consumed_quote",
        ),
        CheckConstraint(
            "cart_version >= 1",
            name="positive_cart_version",
        ),
        CheckConstraint(
            "length(cart_snapshot_hash) = 32 AND length(quote_hash) = 32",
            name="valid_hash_lengths",
        ),
        CheckConstraint(
            "subtotal_paise BETWEEN 1 AND 1000000000000 AND delivery_fee_paise "
            "BETWEEN 0 AND 1000000000000 AND total_paise BETWEEN 1 AND "
            "1000000000000 AND total_paise = subtotal_paise + delivery_fee_paise",
            name="valid_amounts",
        ),
        CheckConstraint(
            "currency = 'INR'",
            name="currency_inr",
        ),
        CheckConstraint(
            "expires_at > created_at",
            name="valid_expiry",
        ),
        CheckConstraint(
            "total_paise <= 200000 OR requires_additional_approval",
            name="high_value_approval",
        ),
        CheckConstraint(
            "approved_at IS NULL OR (approved_at >= created_at AND approved_at < "
            "expires_at AND (invalidated_at IS NULL OR approved_at <= "
            "invalidated_at))",
            name="valid_approval",
        ),
        CheckConstraint(
            "additional_approved_at IS NULL OR (requires_additional_approval AND "
            "approved_at IS NOT NULL AND additional_approved_at > approved_at AND "
            "additional_approved_at < expires_at AND (invalidated_at IS NULL OR "
            "additional_approved_at <= invalidated_at))",
            name="valid_additional_approval",
        ),
        CheckConstraint(
            "invalidated_at IS NULL OR (invalidated_at >= created_at AND "
            "consumed_at IS NULL)",
            name="valid_invalidation",
        ),
        CheckConstraint(
            "consumed_at IS NULL OR (invalidated_at IS NULL AND approved_at IS NOT "
            "NULL AND consumed_at >= approved_at AND consumed_at < expires_at AND "
            "(NOT requires_additional_approval OR (additional_approved_at IS NOT "
            "NULL AND consumed_at >= additional_approved_at)))",
            name="valid_consumption",
        ),
        Index("ix_order_confirmations_user_expiry", "user_id", "expires_at"),
        Index("ix_order_confirmations_cart_version", "cart_id", "cart_version"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    cart_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    cart_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cart_snapshot_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    quote_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    quote_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), nullable=False
    )
    subtotal_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    delivery_fee_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(
        Text, nullable=False, default="INR", server_default=text("'INR'")
    )
    requires_additional_approval: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    additional_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    invalidated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Order(Base):
    """One checked-out cart, one consumed quote and a persistent lifecycle."""

    __tablename__ = "orders"
    __table_args__ = (
        ForeignKeyConstraint(
            [
                "confirmation_id",
                "user_id",
                "cart_id",
                "cart_version",
                "subtotal_paise",
                "delivery_fee_paise",
                "total_paise",
                "quote_hash",
                "created_at",
            ],
            [
                "order_confirmations.id",
                "order_confirmations.user_id",
                "order_confirmations.cart_id",
                "order_confirmations.cart_version",
                "order_confirmations.subtotal_paise",
                "order_confirmations.delivery_fee_paise",
                "order_confirmations.total_paise",
                "order_confirmations.quote_hash",
                "order_confirmations.consumed_at",
            ],
            name="fk_orders_consumed_quote",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "confirmation_id",
            name="uq_orders_confirmation_id",
        ),
        UniqueConstraint(
            "cart_id",
            name="uq_orders_cart_id",
        ),
        UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_orders_user_idempotency",
        ),
        CheckConstraint(
            "length(quote_hash) = 32 AND length(request_hash) = 32",
            name="valid_hash_lengths",
        ),
        CheckConstraint(
            "cart_version >= 1",
            name="positive_cart_version",
        ),
        CheckConstraint(
            "length(idempotency_key) BETWEEN 1 AND 128 AND idempotency_key = "
            "trim(idempotency_key)",
            name="valid_idempotency_key",
        ),
        CheckConstraint(
            "subtotal_paise BETWEEN 1 AND 1000000000000 AND delivery_fee_paise "
            "BETWEEN 0 AND 1000000000000 AND total_paise BETWEEN 1 AND "
            "1000000000000 AND total_paise = subtotal_paise + delivery_fee_paise",
            name="valid_amounts",
        ),
        CheckConstraint(
            "currency = 'INR'",
            name="currency_inr",
        ),
        CheckConstraint(
            "status IN ('placed', 'accepted', 'preparing', 'out_for_delivery', "
            "'delivered', 'cancelled')",
            name="valid_status",
        ),
        CheckConstraint(
            "estimated_delivery_at >= created_at",
            name="valid_eta",
        ),
        CheckConstraint(
            "updated_at >= created_at",
            name="valid_update_time",
        ),
        Index("ix_orders_user_created", "user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    cart_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    confirmation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    cart_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quote_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    request_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    destination_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), nullable=False
    )
    subtotal_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    delivery_fee_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(
        Text, nullable=False, default="INR", server_default=text("'INR'")
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="placed", server_default=text("'placed'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    estimated_delivery_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class OrderItem(Base):
    """Historical catalog identity, names, price and safety metadata."""

    __tablename__ = "order_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name="fk_order_items_order",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "order_id",
            "dish_id",
            name="uq_order_items_order_dish",
        ),
        CheckConstraint(
            "length(trim(dish_id)) > 0 AND length(trim(restaurant_id)) > 0 AND "
            "length(trim(dish_name)) > 0 AND length(trim(restaurant_name)) > 0",
            name="valid_identity",
        ),
        CheckConstraint(
            "veg_type IN ('veg', 'egg', 'nonveg')",
            name="valid_veg_type",
        ),
        CheckConstraint(
            "allergen_metadata_status IN ('known', 'unknown')",
            name="valid_allergen_metadata",
        ),
        CheckConstraint(
            "NOT jain_friendly OR veg_type = 'veg'",
            name="valid_jain_type",
        ),
        CheckConstraint(
            "quantity BETWEEN 1 AND 99",
            name="valid_quantity",
        ),
        CheckConstraint(
            "unit_price_paise BETWEEN 1 AND 1000000000000 AND line_subtotal_paise "
            "BETWEEN 1 AND 1000000000000 AND line_subtotal_paise = "
            "unit_price_paise * quantity",
            name="valid_line_total",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    order_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    dish_id: Mapped[str] = mapped_column(Text, nullable=False)
    restaurant_id: Mapped[str] = mapped_column(Text, nullable=False)
    dish_name: Mapped[str] = mapped_column(Text, nullable=False)
    restaurant_name: Mapped[str] = mapped_column(Text, nullable=False)
    veg_type: Mapped[str] = mapped_column(Text, nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(Boolean, nullable=False)
    allergen_metadata_status: Mapped[str] = mapped_column(Text, nullable=False)
    allergens: Mapped[list[str]] = mapped_column(
        JSONB(none_as_null=True), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_subtotal_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)


class OrderEvent(Base):
    """Ordered lifecycle evidence; service appends events in transactions."""

    __tablename__ = "order_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name="fk_order_events_order",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "order_id",
            "sequence",
            name="uq_order_events_order_sequence",
        ),
        CheckConstraint(
            "sequence >= 1",
            name="positive_sequence",
        ),
        CheckConstraint(
            "(sequence = 1 AND previous_status IS NULL AND new_status = 'placed') "
            "OR (sequence > 1 AND previous_status IS NOT NULL AND "
            "((previous_status = 'placed' AND new_status IN ('accepted', "
            "'cancelled')) OR (previous_status = 'accepted' AND new_status IN "
            "('preparing', 'cancelled')) OR (previous_status = 'preparing' AND "
            "new_status = 'out_for_delivery') OR (previous_status = "
            "'out_for_delivery' AND new_status = 'delivered')))",
            name="valid_transition",
        ),
        Index("ix_order_events_order_time", "order_id", "occurred_at"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    order_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_status: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
