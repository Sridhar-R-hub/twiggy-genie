"""Health and readiness endpoint response schemas."""

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Liveness of the HTTP application only."""

    status: Literal["ok"]
    service: Literal["twiggy-genie"]
    version: str


class ReadinessResponse(BaseModel):
    """Readiness of the application and its database."""

    status: Literal["ready", "not_ready"]
    service: Literal["twiggy-genie"]
    database: Literal[
        "connected",
        "unavailable",
        "not_configured",
    ]
