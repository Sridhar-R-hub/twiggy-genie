"""Health endpoint response schema."""

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Liveness of the HTTP application only, not external dependencies."""

    status: Literal["ok"]
    service: Literal["twiggy-genie"]
    version: str
