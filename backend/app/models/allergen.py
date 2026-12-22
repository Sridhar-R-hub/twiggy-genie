"""Canonical allergen dictionary and dish-allergen mapping."""

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class Allergen(Base):
    """Controlled vocabulary of canonical allergen identifiers."""

    __tablename__ = "allergens"

    __table_args__ = (
        CheckConstraint(
            "id ~ '^[a-z][a-z0-9_]*$'",
            name="valid_canonical_id",
        ),
    )

    id: Mapped[str] = mapped_column(
        Text,
        primary_key=True,
    )


class DishAllergen(Base):
    """Many-to-many association between dishes and allergens."""

    __tablename__ = "dish_allergens"

    __table_args__ = (
        Index(
            "ix_dish_allergens_allergen_dish",
            "allergen_id",
            "dish_id",
        ),
    )

    dish_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "dishes.id",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )

    allergen_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "allergens.id",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
