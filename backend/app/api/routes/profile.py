"""Authenticated profile preferences and normalized allergen management."""

from datetime import UTC, datetime

from fastapi import APIRouter, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.api.dependencies import CurrentUser, DbSession
from backend.app.core.exceptions import ApplicationError
from backend.app.models import Allergen, Profile, ProfileAllergen
from backend.app.schemas.users import ProfilePatch, ProfileResponse

router = APIRouter(prefix="/api/profile", tags=["profile"])


def _profile_response(
    session: Session,
    profile: Profile,
) -> ProfileResponse:
    """Build the authenticated user's profile response."""

    allergen_ids = session.scalars(
        select(ProfileAllergen.allergen_id)
        .where(ProfileAllergen.user_id == profile.user_id)
        .order_by(ProfileAllergen.allergen_id)
    ).all()

    return ProfileResponse(
        user_id=profile.user_id,
        display_name=profile.display_name,
        diet=profile.diet,
        city=profile.city,
        default_budget_paise=profile.default_budget_paise,
        allergens=list(allergen_ids),
    )


@router.get("", response_model=ProfileResponse)
def read_profile(
    user: CurrentUser,
    session: DbSession,
) -> ProfileResponse:
    """Return the authenticated user's profile."""

    profile = session.get(Profile, user.id)

    if profile is None:
        raise ApplicationError(
            "Profile not found.",
            status_code=404,
            code="profile_not_found",
        )

    return _profile_response(session, profile)


@router.patch("", response_model=ProfileResponse)
def update_profile(
    payload: ProfilePatch,
    user: CurrentUser,
    session: DbSession,
) -> ProfileResponse:
    """Update profile preferences and allergens atomically."""

    fields = payload.model_fields_set

    with session.begin():
        # Serialize concurrent profile updates on PostgreSQL.
        profile = session.scalar(
            select(Profile).where(Profile.user_id == user.id).with_for_update()
        )

        if profile is None:
            raise ApplicationError(
                "Profile not found.",
                status_code=404,
                code="profile_not_found",
            )

        # Update only fields explicitly supplied by the user.
        for field in (
            "display_name",
            "diet",
            "city",
            "default_budget_paise",
        ):
            if field in fields:
                setattr(
                    profile,
                    field,
                    getattr(payload, field),
                )

        # Preserve existing allergies unless explicitly updated.
        if "allergens" in fields:
            if payload.allergens is None:
                raise ApplicationError(
                    "Allergens cannot be null.",
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="invalid_allergens",
                )

            requested = set(payload.allergens)

            existing = (
                set(
                    session.scalars(
                        select(Allergen.id).where(Allergen.id.in_(requested))
                    ).all()
                )
                if requested
                else set()
            )

            if requested != existing:
                raise ApplicationError(
                    "One or more allergens are not supported.",
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="unsupported_allergen",
                )

            session.execute(
                delete(ProfileAllergen).where(ProfileAllergen.user_id == user.id)
            )

            session.add_all(
                ProfileAllergen(
                    user_id=user.id,
                    allergen_id=allergen_id,
                )
                for allergen_id in sorted(requested)
            )

        if fields:
            profile.updated_at = datetime.now(UTC)
        session.flush()

        response = _profile_response(session, profile)

    return response
