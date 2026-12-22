"""Restaurant catalog database model."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Double,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class Restaurant(Base):
    """Preserve official restaurant catalog records."""

    __tablename__ = "restaurants"

    __table_args__ = (
        CheckConstraint(
            "latitude BETWEEN -90 AND 90",
            name="valid_latitude",
        ),
        CheckConstraint(
            "longitude BETWEEN -180 AND 180",
            name="valid_longitude",
        ),
        CheckConstraint(
            "price_band BETWEEN 1 AND 4",
            name="valid_price_band",
        ),
        Index(
            "ix_restaurants_city_cuisine",
            "city",
            "cuisine",
        ),
        Index(
            "ix_restaurants_is_open_city",
            "is_open",
            "city",
        ),
        Index(
            "ix_restaurants_rating",
            "rating",
        ),
        Index(
            "ix_restaurants_source_batch_id",
            "source_batch_id",
        ),
    )

    id: Mapped[str] = mapped_column(
        Text,
        primary_key=True,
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

    city: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    cuisine: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    description: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    latitude: Mapped[float] = mapped_column(
        Double,
        nullable=False,
    )

    longitude: Mapped[float] = mapped_column(
        Double,
        nullable=False,
    )

    rating: Mapped[Decimal] = mapped_column(
        Numeric,
        nullable=False,
    )

    open_hours: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    is_open: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )

    price_band: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
    )

    source_payload: Mapped[dict | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )
