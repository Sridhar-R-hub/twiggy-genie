"""Add order persistence and database-backed confirmation constraints.

Revision ID: c8f5a3d20b71
Revises: b7e4f2a19c60
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

revision: str = "c8f5a3d20b71"
down_revision: str | Sequence[str] | None = "b7e4f2a19c60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add order tables and an ownership key without rewriting existing rows."""
    op.create_unique_constraint("uq_carts_id_user_id", "carts", ["id", "user_id"])
    op.create_table(
        "order_confirmations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cart_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cart_version", sa.BigInteger(), nullable=False),
        sa.Column("cart_snapshot_hash", sa.LargeBinary(), nullable=False),
        sa.Column("quote_hash", sa.LargeBinary(), nullable=False),
        sa.Column(
            "quote_snapshot", postgresql.JSONB(none_as_null=True), nullable=False
        ),
        sa.Column("subtotal_paise", sa.BigInteger(), nullable=False),
        sa.Column("delivery_fee_paise", sa.BigInteger(), nullable=False),
        sa.Column("total_paise", sa.BigInteger(), nullable=False),
        sa.Column(
            "currency", sa.Text(), nullable=False, server_default=sa.text("'INR'")
        ),
        sa.Column("requires_additional_approval", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("additional_approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_order_confirmations_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["cart_id", "user_id"],
            ["carts.id", "carts.user_id"],
            name="fk_order_confirmations_cart_owner",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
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
        sa.CheckConstraint(
            "cart_version >= 1",
            name="positive_cart_version",
        ),
        sa.CheckConstraint(
            "length(cart_snapshot_hash) = 32 AND length(quote_hash) = 32",
            name="valid_hash_lengths",
        ),
        sa.CheckConstraint(
            "subtotal_paise BETWEEN 1 AND 1000000000000 AND delivery_fee_paise "
            "BETWEEN 0 AND 1000000000000 AND total_paise BETWEEN 1 AND "
            "1000000000000 AND total_paise = subtotal_paise + delivery_fee_paise",
            name="valid_amounts",
        ),
        sa.CheckConstraint(
            "currency = 'INR'",
            name="currency_inr",
        ),
        sa.CheckConstraint(
            "expires_at > created_at",
            name="valid_expiry",
        ),
        sa.CheckConstraint(
            "total_paise <= 200000 OR requires_additional_approval",
            name="high_value_approval",
        ),
        sa.CheckConstraint(
            "approved_at IS NULL OR (approved_at >= created_at AND approved_at < "
            "expires_at AND (invalidated_at IS NULL OR approved_at <= "
            "invalidated_at))",
            name="valid_approval",
        ),
        sa.CheckConstraint(
            "additional_approved_at IS NULL OR (requires_additional_approval AND "
            "approved_at IS NOT NULL AND additional_approved_at > approved_at AND "
            "additional_approved_at < expires_at AND (invalidated_at IS NULL OR "
            "additional_approved_at <= invalidated_at))",
            name="valid_additional_approval",
        ),
        sa.CheckConstraint(
            "invalidated_at IS NULL OR (invalidated_at >= created_at AND "
            "consumed_at IS NULL)",
            name="valid_invalidation",
        ),
        sa.CheckConstraint(
            "consumed_at IS NULL OR (invalidated_at IS NULL AND approved_at IS NOT "
            "NULL AND consumed_at >= approved_at AND consumed_at < expires_at AND "
            "(NOT requires_additional_approval OR (additional_approved_at IS NOT "
            "NULL AND consumed_at >= additional_approved_at)))",
            name="valid_consumption",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_order_confirmations"),
    )
    op.create_index(
        "ix_order_confirmations_user_expiry",
        "order_confirmations",
        ["user_id", "expires_at"],
    )
    op.create_index(
        "ix_order_confirmations_cart_version",
        "order_confirmations",
        ["cart_id", "cart_version"],
    )
    op.create_table(
        "orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cart_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("confirmation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cart_version", sa.BigInteger(), nullable=False),
        sa.Column("quote_hash", sa.LargeBinary(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.LargeBinary(), nullable=False),
        sa.Column(
            "destination_snapshot", postgresql.JSONB(none_as_null=True), nullable=False
        ),
        sa.Column("subtotal_paise", sa.BigInteger(), nullable=False),
        sa.Column("delivery_fee_paise", sa.BigInteger(), nullable=False),
        sa.Column("total_paise", sa.BigInteger(), nullable=False),
        sa.Column(
            "currency", sa.Text(), nullable=False, server_default=sa.text("'INR'")
        ),
        sa.Column(
            "status", sa.Text(), nullable=False, server_default=sa.text("'placed'")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("estimated_delivery_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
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
        sa.UniqueConstraint(
            "confirmation_id",
            name="uq_orders_confirmation_id",
        ),
        sa.UniqueConstraint(
            "cart_id",
            name="uq_orders_cart_id",
        ),
        sa.UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_orders_user_idempotency",
        ),
        sa.CheckConstraint(
            "length(quote_hash) = 32 AND length(request_hash) = 32",
            name="valid_hash_lengths",
        ),
        sa.CheckConstraint(
            "cart_version >= 1",
            name="positive_cart_version",
        ),
        sa.CheckConstraint(
            "length(idempotency_key) BETWEEN 1 AND 128 AND idempotency_key = "
            "trim(idempotency_key)",
            name="valid_idempotency_key",
        ),
        sa.CheckConstraint(
            "subtotal_paise BETWEEN 1 AND 1000000000000 AND delivery_fee_paise "
            "BETWEEN 0 AND 1000000000000 AND total_paise BETWEEN 1 AND "
            "1000000000000 AND total_paise = subtotal_paise + delivery_fee_paise",
            name="valid_amounts",
        ),
        sa.CheckConstraint(
            "currency = 'INR'",
            name="currency_inr",
        ),
        sa.CheckConstraint(
            "status IN ('placed', 'accepted', 'preparing', 'out_for_delivery', "
            "'delivered', 'cancelled')",
            name="valid_status",
        ),
        sa.CheckConstraint(
            "estimated_delivery_at >= created_at",
            name="valid_eta",
        ),
        sa.CheckConstraint(
            "updated_at >= created_at",
            name="valid_update_time",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_orders"),
    )
    op.create_index("ix_orders_user_created", "orders", ["user_id", "created_at"])
    op.create_table(
        "order_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dish_id", sa.Text(), nullable=False),
        sa.Column("restaurant_id", sa.Text(), nullable=False),
        sa.Column("dish_name", sa.Text(), nullable=False),
        sa.Column("restaurant_name", sa.Text(), nullable=False),
        sa.Column("veg_type", sa.Text(), nullable=False),
        sa.Column("jain_friendly", sa.Boolean(), nullable=False),
        sa.Column("allergen_metadata_status", sa.Text(), nullable=False),
        sa.Column("allergens", postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_paise", sa.BigInteger(), nullable=False),
        sa.Column("line_subtotal_paise", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name="fk_order_items_order",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "order_id",
            "dish_id",
            name="uq_order_items_order_dish",
        ),
        sa.CheckConstraint(
            "length(trim(dish_id)) > 0 AND length(trim(restaurant_id)) > 0 AND "
            "length(trim(dish_name)) > 0 AND length(trim(restaurant_name)) > 0",
            name="valid_identity",
        ),
        sa.CheckConstraint(
            "veg_type IN ('veg', 'egg', 'nonveg')",
            name="valid_veg_type",
        ),
        sa.CheckConstraint(
            "allergen_metadata_status IN ('known', 'unknown')",
            name="valid_allergen_metadata",
        ),
        sa.CheckConstraint(
            "NOT jain_friendly OR veg_type = 'veg'",
            name="valid_jain_type",
        ),
        sa.CheckConstraint(
            "quantity BETWEEN 1 AND 99",
            name="valid_quantity",
        ),
        sa.CheckConstraint(
            "unit_price_paise BETWEEN 1 AND 1000000000000 AND line_subtotal_paise "
            "BETWEEN 1 AND 1000000000000 AND line_subtotal_paise = "
            "unit_price_paise * quantity",
            name="valid_line_total",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_order_items"),
    )
    op.create_table(
        "order_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("previous_status", sa.Text(), nullable=True),
        sa.Column("new_status", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name="fk_order_events_order",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "order_id",
            "sequence",
            name="uq_order_events_order_sequence",
        ),
        sa.CheckConstraint(
            "sequence >= 1",
            name="positive_sequence",
        ),
        sa.CheckConstraint(
            "(sequence = 1 AND previous_status IS NULL AND new_status = 'placed') "
            "OR (sequence > 1 AND previous_status IS NOT NULL AND "
            "((previous_status = 'placed' AND new_status IN ('accepted', "
            "'cancelled')) OR (previous_status = 'accepted' AND new_status IN "
            "('preparing', 'cancelled')) OR (previous_status = 'preparing' AND "
            "new_status = 'out_for_delivery') OR (previous_status = "
            "'out_for_delivery' AND new_status = 'delivered')))",
            name="valid_transition",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_order_events"),
    )
    op.create_index(
        "ix_order_events_order_time", "order_events", ["order_id", "occurred_at"]
    )


def downgrade() -> None:
    """Only remove an empty order schema, under exclusive transactional locks."""
    if context.is_offline_mode():
        raise RuntimeError("Order downgrade requires an online empty-table check.")
    connection = op.get_bind()
    connection.execute(
        sa.text(
            "LOCK TABLE carts, order_confirmations, orders, order_items, "
            "order_events IN ACCESS EXCLUSIVE MODE"
        )
    )
    populated = connection.execute(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM order_confirmations) OR "
            "EXISTS (SELECT 1 FROM orders) OR "
            "EXISTS (SELECT 1 FROM order_items) OR "
            "EXISTS (SELECT 1 FROM order_events)"
        )
    ).scalar_one()
    if populated:
        raise RuntimeError(
            "Order downgrade refused: order or confirmation records exist."
        )
    # PostgreSQL removes table-owned indexes and constraints with each table.
    op.drop_table("order_events")
    op.drop_table("order_items")
    op.drop_table("orders")
    op.drop_table("order_confirmations")
    op.drop_constraint("uq_carts_id_user_id", "carts", type_="unique")
