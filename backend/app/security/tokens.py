"""HS256 JWT creation and validation for API bearer tokens."""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt

from backend.app.core.config import Settings


class TokenConfigurationError(RuntimeError):
    """Authentication was invoked without safe signing configuration."""


def signing_key(settings: Settings) -> str:
    """Return a configured strong key; never generate or log a signing secret."""
    configured = settings.jwt_secret_key
    if configured is None:
        raise TokenConfigurationError("Authentication signing key is not configured.")
    key = configured.get_secret_value()
    if len(key.encode("utf-8")) < 32:
        raise TokenConfigurationError("Authentication signing key is too short.")
    return key


def create_access_token(user_id: UUID, settings: Settings) -> str:
    """Issue a short-lived access token bound to configured issuer and audience."""
    now = datetime.now(UTC)
    expires = now + timedelta(minutes=settings.access_token_expire_minutes)
    claims = {
        "sub": str(user_id),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "nbf": now,
        "exp": expires,
        "jti": secrets.token_urlsafe(24),
        "token_use": "access",
    }
    return jwt.encode(claims, signing_key(settings), algorithm="HS256")


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Verify signature and required claims using a fixed allowlisted algorithm."""
    return jwt.decode(
        token,
        signing_key(settings),
        algorithms=["HS256"],
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        options={
            "require": ["sub", "iss", "aud", "iat", "nbf", "exp", "jti", "token_use"],
            "verify_signature": True,
            "verify_exp": True,
            "verify_iss": True,
            "verify_aud": True,
        },
    )
