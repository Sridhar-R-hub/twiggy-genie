"""Reusable API dependencies for database sessions and authenticated identity."""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.core.config import Settings
from backend.app.core.exceptions import ApplicationError
from backend.app.db.session import DatabaseManager
from backend.app.models import User
from backend.app.security.tokens import TokenConfigurationError, decode_access_token

_bearer_scheme = HTTPBearer(auto_error=False, scheme_name="BearerAuth")
BearerCredentials = Annotated[
    HTTPAuthorizationCredentials | None,
    Depends(_bearer_scheme),
]


def get_database(request: Request) -> DatabaseManager:
    """Return the lifespan-owned database manager or a safe unavailable error."""
    database = getattr(request.app.state, "db", None)
    if database is None:
        raise ApplicationError(
            "Database service is unavailable.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="database_unavailable",
        )
    return database


def get_session(request: Request) -> Iterator[Session]:
    """Yield a request-scoped session; write endpoints own explicit transactions."""
    database = get_database(request)
    with database.session_factory() as session:
        yield session


def get_current_user(
    request: Request,
    credentials: BearerCredentials,
) -> User:
    """Validate bearer claims and resolve an active user from the database."""
    if credentials is None or credentials.scheme.casefold() != "bearer":
        raise ApplicationError(
            "Authentication failed.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="authentication_failed",
            headers={"WWW-Authenticate": "Bearer"},
        )

    database = get_database(request)
    settings: Settings = request.app.state.settings
    try:
        claims = decode_access_token(credentials.credentials, settings)
        user_id = UUID(claims["sub"])
        if claims.get("token_use") != "access":
            raise ValueError("Wrong token type")
    except TokenConfigurationError as exc:
        raise ApplicationError(
            "Authentication is not configured.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="authentication_unavailable",
        ) from exc
    except (jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise ApplicationError(
            "Authentication failed.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="authentication_failed",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    with database.session_factory() as session:
        user = session.get(User, user_id)
        if user is None or not user.is_active:
            raise ApplicationError(
                "Authentication failed.",
                status_code=status.HTTP_401_UNAUTHORIZED,
                code="authentication_failed",
                headers={"WWW-Authenticate": "Bearer"},
            )
        # Return a detached ORM object; authorization uses its immutable UUID only.
        session.expunge(user)
        return user


CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[Session, Depends(get_session)]
