"""Signup, login, and authenticated identity endpoints."""

import secrets
from functools import lru_cache

from fastapi import APIRouter, Request, status
from sqlalchemy.exc import IntegrityError

from backend.app.api.dependencies import CurrentUser, DbSession
from backend.app.core.exceptions import ApplicationError
from backend.app.models import Profile, User
from backend.app.schemas.auth import (
    LoginRequest,
    PublicUser,
    SignupRequest,
    TokenResponse,
)
from backend.app.security.passwords import (
    hash_password,
    password_needs_rehash,
    verify_password,
)
from backend.app.security.tokens import (
    TokenConfigurationError,
    create_access_token,
    signing_key,
)

router = APIRouter(prefix="/api/auth", tags=["authentication"])


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """Use a process-local Argon2id hash to reduce login account-enumeration timing."""
    return hash_password(secrets.token_urlsafe(32))


def _normalized_email(email: str) -> str:
    return email.strip().casefold()


def _issue_response(user: User, request: Request) -> TokenResponse:
    settings = request.app.state.settings
    try:
        token = create_access_token(user.id, settings)
    except TokenConfigurationError as exc:
        raise ApplicationError(
            "Authentication is not configured.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="authentication_unavailable",
        ) from exc
    return TokenResponse(access_token=token, user=PublicUser.model_validate(user))


@router.post(
    "/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED
)
def signup(
    payload: SignupRequest,
    request: Request,
    session: DbSession,
) -> TokenResponse:
    """Create a user and profile; duplicate email responses reveal no account data."""
    try:
        signing_key(request.app.state.settings)
    except TokenConfigurationError as exc:
        raise ApplicationError(
            "Authentication is not configured.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="authentication_unavailable",
        ) from exc

    user = User(
        email=_normalized_email(str(payload.email)),
        password_hash=hash_password(payload.password),
    )
    try:
        with session.begin():
            session.add(user)
            session.flush()
            session.add(Profile(user_id=user.id))
    except IntegrityError:
        raise ApplicationError(
            "Unable to create an account with those credentials.",
            status_code=status.HTTP_409_CONFLICT,
            code="registration_conflict",
        ) from None

    return _issue_response(user, request)


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    session: DbSession,
) -> TokenResponse:
    """Authenticate with a generic failure response for every invalid credential."""
    try:
        signing_key(request.app.state.settings)
    except TokenConfigurationError as exc:
        raise ApplicationError(
            "Authentication is not configured.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="authentication_unavailable",
        ) from exc

    user = (
        session.query(User)
        .filter(User.email == _normalized_email(str(payload.email)))
        .one_or_none()
    )
    stored_hash = user.password_hash if user is not None else _dummy_hash()
    verified = verify_password(stored_hash, payload.password)
    if not verified or user is None or not user.is_active:
        raise ApplicationError(
            "Invalid email or password.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="authentication_failed",
        )

    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
        session.add(user)
        session.commit()
        session.refresh(user)

    return _issue_response(user, request)


@router.get("/me", response_model=PublicUser)
def get_me(user: CurrentUser) -> PublicUser:
    """Return only non-sensitive information for the authenticated principal."""
    return PublicUser.model_validate(user)
