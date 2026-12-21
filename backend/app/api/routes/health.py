"""Unauthenticated health and readiness endpoints."""

from fastapi import APIRouter, Request, Response, status

from backend.app.schemas.health import (
    HealthResponse,
    ReadinessResponse,
)

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Check API health",
)
async def health_check(request: Request) -> HealthResponse:
    """Report that the HTTP application is serving requests."""
    settings = request.app.state.settings

    return HealthResponse(
        status="ok",
        service="twiggy-genie",
        version=settings.app_version,
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Check application readiness",
    responses={503: {"model": ReadinessResponse}},
)
def readiness_check(
    request: Request,
    response: Response,
) -> ReadinessResponse:
    """Check whether PostgreSQL is available."""

    database = getattr(request.app.state, "db", None)

    if database is None:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

        return ReadinessResponse(
            status="not_ready",
            service="twiggy-genie",
            database="not_configured",
        )

    if not database.ping():
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

        return ReadinessResponse(
            status="not_ready",
            service="twiggy-genie",
            database="unavailable",
        )

    return ReadinessResponse(
        status="ready",
        service="twiggy-genie",
        database="connected",
    )
