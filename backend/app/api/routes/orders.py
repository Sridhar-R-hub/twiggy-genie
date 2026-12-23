"""Owner-scoped simulated order endpoints; approval is a direct human flow."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from backend.app.api.dependencies import CurrentUser, DbSession
from backend.app.schemas.order_api import (
    ApprovalRequest,
    EventResponse,
    OrderResponse,
    PlaceRequest,
    PreviewRequest,
    PreviewResponse,
)
from backend.app.services import orders

router = APIRouter(prefix="/api/orders", tags=["orders"])


def policy(request: Request) -> orders.OrderPolicy:
    settings = request.app.state.settings
    return orders.OrderPolicy(
        expiry_seconds=settings.confirmation_expiry_seconds,
        high_value_threshold_paise=settings.high_value_order_threshold * 100,
        evaluation_consent_enabled=(
            settings.evaluation_endpoint_enabled
            and settings.evaluation_order_consent_enabled
        ),
        simulation_enabled=settings.order_simulation_enabled,
    )


@router.post("/preview", response_model=PreviewResponse)
def preview(
    payload: PreviewRequest,
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
):
    """Create a reviewable, unapproved quote based on current catalog values."""
    response.headers["Cache-Control"] = "no-store"
    return orders.preview_order(
        session,
        user_id=user.id,
        expected=payload.expected.to_revision(),
        max_total_paise=payload.max_total_paise,
        policy=policy(request),
    )


@router.post("/approve", response_model=PreviewResponse)
def approve(
    payload: ApprovalRequest,
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
):
    """Direct reauthentication and approval; not an MCP tool."""
    response.headers["Cache-Control"] = "no-store"
    return orders.approve_order(
        session,
        user_id=user.id,
        confirmation_id=payload.confirmation_id,
        quote_hash=payload.quote_hash,
        total_paise=payload.total_paise,
        confirmed=payload.confirmed,
        stage=payload.stage,
        password=payload.password.get_secret_value() if payload.password else None,
        evaluation_acknowledged=payload.evaluation_acknowledged,
        policy=policy(request),
    )


@router.post("", response_model=OrderResponse)
def place(
    payload: PlaceRequest,
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"
    return orders.place_order(
        session,
        user_id=user.id,
        confirmation_id=payload.confirmation_id,
        quote_hash=payload.quote_hash,
        total_paise=payload.total_paise,
        idempotency_key=payload.idempotency_key,
        policy=policy(request),
    )


@router.get("", response_model=list[OrderResponse])
def list_orders(
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    response.headers["Cache-Control"] = "no-store"
    return orders.list_orders(
        session, user_id=user.id, limit=limit, offset=offset, policy=policy(request)
    )


@router.get("/{order_id}", response_model=OrderResponse)
def track(
    order_id: UUID,
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"
    return orders.track_order(
        session, user_id=user.id, order_id=order_id, policy=policy(request)
    )


@router.get("/{order_id}/events", response_model=list[EventResponse])
def events(
    order_id: UUID,
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"
    return orders.track_order(
        session, user_id=user.id, order_id=order_id, policy=policy(request)
    )["events"]


@router.post("/{order_id}/cancel", response_model=OrderResponse)
def cancel(
    order_id: UUID,
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"
    return orders.cancel_order(
        session, user_id=user.id, order_id=order_id, policy=policy(request)
    )
