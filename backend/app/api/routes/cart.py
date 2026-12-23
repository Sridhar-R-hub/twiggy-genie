"""Authenticated REST cart endpoints using the shared transactional service."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from backend.app.api.dependencies import CurrentUser, DbSession
from backend.app.core.exceptions import ApplicationError
from backend.app.schemas.cart_api import (
    CartAddRequest,
    CartDeleteQuery,
    CartQuantityRequest,
    CartResponse,
    CartRevalidationRequest,
    CartValidationResponse,
)
from backend.app.services.cart import (
    add_to_cart,
    remove_cart_item,
    revalidate_cart,
    set_cart_item_quantity,
    view_cart,
)

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartResponse)
def read_cart(
    user: CurrentUser, session: DbSession, response: Response
) -> CartResponse:
    """Read the owned active cart without creating one."""
    response.headers["Cache-Control"] = "no-store"
    return CartResponse.model_validate(view_cart(session, user_id=user.id))


@router.post("/items", response_model=CartResponse)
def add_item(
    payload: CartAddRequest,
    user: CurrentUser,
    session: DbSession,
    response: Response,
) -> CartResponse:
    """Add units of an eligible catalog dish at the exact expected revision."""
    response.headers["Cache-Control"] = "no-store"
    return CartResponse.model_validate(
        add_to_cart(
            session,
            user_id=user.id,
            expected=payload.expected.to_revision(),
            dish_id=payload.dish_id,
            quantity=payload.quantity,
        )
    )


@router.patch("/items/{item_id}", response_model=CartResponse)
def update_item(
    item_id: UUID,
    payload: CartQuantityRequest,
    user: CurrentUser,
    session: DbSession,
    response: Response,
) -> CartResponse:
    """Set the absolute quantity of an owned line using its opaque UUID."""
    response.headers["Cache-Control"] = "no-store"
    return CartResponse.model_validate(
        set_cart_item_quantity(
            session,
            user_id=user.id,
            expected=payload.expected.to_revision(),
            item_id=item_id,
            quantity=payload.quantity,
        )
    )


@router.delete("/items/{item_id}", response_model=CartResponse)
def delete_item(
    item_id: UUID,
    params: Annotated[CartDeleteQuery, Query()],
    request: Request,
    user: CurrentUser,
    session: DbSession,
    response: Response,
) -> CartResponse:
    """Remove an owned line; blocked items can always be removed."""
    if any(
        len(request.query_params.getlist(key)) != 1 for key in ("cart_id", "version")
    ):
        raise ApplicationError(
            "Supply exactly one cart ID and version.",
            status_code=422,
            code="invalid_cart_precondition",
        )
    response.headers["Cache-Control"] = "no-store"
    return CartResponse.model_validate(
        remove_cart_item(
            session,
            user_id=user.id,
            expected=params.to_revision(),
            item_id=item_id,
        )
    )


@router.post("/revalidate", response_model=CartValidationResponse)
def validate_cart(
    payload: CartRevalidationRequest,
    user: CurrentUser,
    session: DbSession,
    response: Response,
) -> CartValidationResponse:
    """Assess current catalog declarations, availability and subtotal.

    A passing assessment is not a guarantee of food safety or an order,
    payment, reservation, final price or authorization to place an order.
    """
    response.headers["Cache-Control"] = "no-store"
    return CartValidationResponse.model_validate(
        revalidate_cart(
            session,
            user_id=user.id,
            expected=payload.expected.to_revision(),
            max_subtotal_paise=payload.max_subtotal_paise,
            expected_snapshot_hash=payload.expected_snapshot_hash,
        )
    )
