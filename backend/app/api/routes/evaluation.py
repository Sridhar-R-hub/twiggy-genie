"""Competition evaluation-user token issuance."""

import secrets

from fastapi import APIRouter, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.api.dependencies import DbSession
from backend.app.core.exceptions import ApplicationError
from backend.app.models import Allergen, Profile, ProfileAllergen, Restaurant, User
from backend.app.schemas.users import EvaluationTokenRequest, EvaluationTokenResponse
from backend.app.security.passwords import hash_password
from backend.app.security.tokens import (
    TokenConfigurationError,
    create_access_token,
    signing_key,
)

router = APIRouter(prefix="/api/eval", tags=["evaluation"])


def _get_supported_city(session: Session, requested_city: str) -> str:
    cities = session.scalars(select(Restaurant.city).distinct()).all()

    if not cities:
        raise ApplicationError(
            "Restaurant catalog is unavailable.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="catalog_unavailable",
        )

    matches = {city.casefold(): city for city in cities}
    canonical = matches.get(requested_city.strip().casefold())

    if canonical is None:
        raise ApplicationError(
            "City is not supported by the current restaurant catalog.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="unsupported_city",
        )

    return canonical


@router.post("/token", response_model=EvaluationTokenResponse)
def create_evaluation_token(
    payload: EvaluationTokenRequest,
    request: Request,
    session: DbSession,
) -> EvaluationTokenResponse:
    """Create a fresh isolated evaluator account using the competition contract."""

    settings = request.app.state.settings

    if not settings.evaluation_endpoint_enabled:
        raise ApplicationError(
            "Evaluation token issuance is disabled.",
            status_code=status.HTTP_404_NOT_FOUND,
            code="evaluation_unavailable",
        )

    try:
        signing_key(settings)
    except TokenConfigurationError as exc:
        raise ApplicationError(
            "Authentication is not configured.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="authentication_unavailable",
        ) from exc

    user_id = None

    try:
        with session.begin():
            city = _get_supported_city(session, payload.city)

            requested_allergens = set(payload.allergens)

            existing_allergens = (
                set(
                    session.scalars(
                        select(Allergen.id).where(Allergen.id.in_(requested_allergens))
                    ).all()
                )
                if requested_allergens
                else set()
            )

            if requested_allergens != existing_allergens:
                raise ApplicationError(
                    "One or more allergens are not supported.",
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="unsupported_allergen",
                )

            # Step 1: Create the evaluation user.
            user = User(
                email=f"eval+{secrets.token_hex(16)}@evaluation.example.com",
                password_hash=hash_password(secrets.token_urlsafe(32)),
                is_active=True,
                is_evaluation=True,
            )

            session.add(user)
            session.flush()

            user_id = user.id

            budget_paise = (
                int(payload.budget * 100) if payload.budget is not None else None
            )

            # Step 2: Create the parent profile.
            session.add(
                Profile(
                    user_id=user.id,
                    diet=payload.diet,
                    city=city,
                    default_budget_paise=budget_paise,
                )
            )

            # Persist the profile before inserting dependent allergens.
            session.flush()

            # Step 3: Create allergen associations.
            session.add_all(
                ProfileAllergen(
                    user_id=user.id,
                    allergen_id=allergen_id,
                )
                for allergen_id in sorted(requested_allergens)
            )

            # Validate dependent records within the same transaction.
            session.flush()

    except IntegrityError:
        # Do not expose generated identity or database constraint details.
        raise ApplicationError(
            "Unable to create an evaluation identity.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="evaluation_identity_unavailable",
        ) from None

    assert user_id is not None

    return EvaluationTokenResponse(token=create_access_token(user_id, settings))
