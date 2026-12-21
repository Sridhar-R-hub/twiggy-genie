"""Unauthenticated service health endpoint."""

from fastapi import APIRouter, Request

from backend.app.schemas.health import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, summary="Check API health")
async def health_check(request: Request) -> HealthResponse:
    """Report that the HTTP application is serving requests."""
    settings = request.app.state.settings
    return HealthResponse(
        status="ok", service="twiggy-genie", version=settings.app_version
    )
