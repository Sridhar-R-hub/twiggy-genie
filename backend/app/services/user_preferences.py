"""Load authenticated user safety preferences from PostgreSQL."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.guardrails.food_safety import (
    SafetyPreferences,
)
from backend.app.models.user import (
    Profile,
    ProfileAllergen,
    User,
)


class UserPreferencesNotFoundError(LookupError):
    """Active user or required profile could not be found."""


@dataclass(frozen=True, slots=True)
class UserPreferences:
    """Stored preferences for an authenticated user."""

    user_id: UUID
    safety: SafetyPreferences
    city: str | None
    default_budget_paise: int | None


def load_user_preferences(
    session: Session,
    *,
    user_id: UUID,
) -> UserPreferences:
    """Load current preferences using one database query.

    The user identifier must originate from verified
    authentication, never from an untrusted request body.
    """

    if not isinstance(user_id, UUID):
        raise ValueError("A valid authenticated user identifier is required.")

    statement = (
        select(
            Profile.user_id,
            Profile.diet,
            Profile.city,
            Profile.default_budget_paise,
            ProfileAllergen.allergen_id,
        )
        .select_from(Profile)
        .join(
            User,
            User.id == Profile.user_id,
        )
        .outerjoin(
            ProfileAllergen,
            ProfileAllergen.user_id == Profile.user_id,
        )
        .where(
            User.id == user_id,
            User.is_active.is_(True),
        )
        .order_by(ProfileAllergen.allergen_id)
    )

    rows = session.execute(statement).mappings().all()

    if not rows:
        raise UserPreferencesNotFoundError("Active user preferences not found.")

    profile = rows[0]

    allergens = frozenset(
        row["allergen_id"] for row in rows if row["allergen_id"] is not None
    )

    safety = SafetyPreferences(
        diet=profile["diet"],
        allergens=allergens,
    )

    return UserPreferences(
        user_id=profile["user_id"],
        safety=safety,
        city=profile["city"],
        default_budget_paise=(profile["default_budget_paise"]),
    )
