"""add versioned carts

Revision ID: b7e4f2a19c60
Revises: a6b0f3d9c2e1
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import postgresql

revision: str = "b7e4f2a19c60"
down_revision: str | Sequence[str] | None = "a6b0f3d9c2e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add cart storage without modifying catalog or authentication records."""
    op.create_table(
        "carts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "status", sa.Text(), nullable=False, server_default=sa.text("'active'")
        ),
        sa.Column(
            "version", sa.BigInteger(), nullable=False, server_default=sa.text("1")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'checked_out', 'abandoned')", name="valid_status"
        ),
        sa.CheckConstraint("version >= 1", name="positive_version"),
        sa.CheckConstraint(
            "(status = 'active' AND closed_at IS NULL) OR "
            "(status IN ('checked_out', 'abandoned') AND closed_at IS NOT NULL)",
            name="valid_status_closure",
        ),
        sa.CheckConstraint(
            "closed_at IS NULL OR closed_at >= created_at", name="valid_closure_time"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_carts_user_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_carts"),
    )
    op.create_index(
        "uq_carts_one_active_per_user",
        "carts",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index("ix_carts_user_id_status", "carts", ["user_id", "status"])
    op.create_table(
        "cart_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cart_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dish_id", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("quantity BETWEEN 1 AND 99", name="valid_quantity"),
        sa.ForeignKeyConstraint(
            ["cart_id"],
            ["carts.id"],
            name="fk_cart_items_cart_id_carts",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dish_id"],
            ["dishes.id"],
            name="fk_cart_items_dish_id_dishes",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_cart_items"),
        sa.UniqueConstraint("cart_id", "dish_id", name="uq_cart_items_cart_id_dish_id"),
    )
    op.create_index("ix_cart_items_dish_id", "cart_items", ["dish_id"])


def downgrade() -> None:
    """Refuse to remove populated cart tables; never discard customer carts."""
    if context.is_offline_mode():
        raise RuntimeError("Cart downgrade requires an online empty-table check.")
    connection = op.get_bind()
    connection.execute(sa.text("LOCK TABLE carts, cart_items IN ACCESS EXCLUSIVE MODE"))
    populated = connection.execute(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM carts) OR EXISTS (SELECT 1 FROM cart_items)"
        )
    ).scalar_one()
    if populated:
        raise RuntimeError("Cart downgrade refused: cart records exist.")
    op.drop_index("ix_cart_items_dish_id", table_name="cart_items")
    op.drop_table("cart_items")
    op.drop_index("ix_carts_user_id_status", table_name="carts")
    op.drop_index("uq_carts_one_active_per_user", table_name="carts")
    op.drop_table("carts")
