"""Dish catalog database model."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class Dish(Base):
    """Preserve official menu items and food safety metadata."""

    __tablename__ = "dishes"

    __table_args__ = (
        CheckConstraint(
            "veg_type IN ('veg', 'egg', 'nonveg')",
            name="valid_veg_type",
        ),
        CheckConstraint(
            "spice_level BETWEEN 0 AND 5",
            name="valid_spice_level",
        ),
        CheckConstraint(
            "price_paise > 0",
            name="positive_price",
        ),
        CheckConstraint(
            "prep_minutes > 0",
            name="positive_prep_minutes",
        ),
        CheckConstraint(
            "allergen_metadata_status IN ('known', 'unknown')",
            name="valid_allergen_metadata_status",
        ),
        Index(
            "ix_dishes_restaurant_price",
            "restaurant_id",
            "price_paise",
        ),
        Index(
            "ix_dishes_veg_type_spice",
            "veg_type",
            "spice_level",
        ),
        Index(
            "ix_dishes_source_batch_id",
            "source_batch_id",
        ),
    )

    id: Mapped[str] = mapped_column(
        Text,
        primary_key=True,
    )

    restaurant_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "restaurants.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    source_batch_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "ingestion_batches.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    veg_type: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    jain_friendly: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )

    spice_level: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
    )

    price_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    prep_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    rating: Mapped[Decimal] = mapped_column(
        Numeric,
        nullable=False,
    )

    allergen_metadata_status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    source_payload: Mapped[dict | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )
