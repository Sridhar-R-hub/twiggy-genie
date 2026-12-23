"""Strict HTTP contracts for the authenticated, versioned cart."""

import re
from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.services.cart import (
    MAX_LINE_QUANTITY,
    MAX_VERSION,
    CartRevision,
)

Quantity = Annotated[int, Field(strict=True, ge=1, le=MAX_LINE_QUANTITY)]
Version = Annotated[int, Field(strict=True, ge=0, le=MAX_VERSION)]
SubtotalLimit = Annotated[int, Field(strict=True, ge=0, le=MAX_VERSION)]
SnapshotHash = Annotated[
    str, Field(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)
]


class CartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CartRevisionRequest(CartInput):
    """The exact revision last read by the caller, including absent-cart state."""

    cart_id: UUID | None
    version: Version

    @model_validator(mode="after")
    def valid_revision(self) -> "CartRevisionRequest":
        self.to_revision()
        return self

    def to_revision(self) -> CartRevision:
        return CartRevision(self.cart_id, self.version)


class CartAddRequest(CartInput):
    expected: CartRevisionRequest
    dish_id: str = Field(min_length=1, max_length=128)
    quantity: Quantity

    @field_validator("dish_id")
    @classmethod
    def validate_dish_id(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("Invalid dish identifier.")
        return value


class CartQuantityRequest(CartInput):
    expected: CartRevisionRequest
    quantity: Quantity


class CartDeleteQuery(CartInput):
    """DELETE uses a mandatory query-string precondition, not a request body."""

    cart_id: UUID
    version: int = Field(ge=1, le=MAX_VERSION)

    @field_validator("version", mode="before")
    @classmethod
    def validate_query_version(cls, value: object) -> object:
        if isinstance(value, str):
            if re.fullmatch(r"[0-9]{1,19}", value) is None:
                raise ValueError("Invalid cart version.")
        elif type(value) is not int:
            raise ValueError("Invalid cart version.")
        return value

    def to_revision(self) -> CartRevision:
        return CartRevision(self.cart_id, self.version)


class CartRevalidationRequest(CartInput):
    expected: CartRevisionRequest
    max_subtotal_paise: SubtotalLimit | None = None
    expected_snapshot_hash: SnapshotHash | None = None


class CartOutput(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CartRevisionResponse(CartOutput):
    cart_id: UUID | None
    version: int


class CartIssueResponse(CartOutput):
    code: str
    message: str


class CartLineResponse(CartOutput):
    item_id: UUID
    dish_id: str
    dish_name: str | None
    restaurant_id: str | None
    restaurant_name: str | None
    quantity: int
    unit_price_paise: int | None
    line_subtotal_paise: int | None
    veg_type: str | None
    jain_friendly: bool | None
    allergens: tuple[str, ...] | None
    allergen_metadata_status: str | None
    eligible: bool
    issues: tuple[CartIssueResponse, ...]


class CartResponse(CartOutput):
    """Current merchandise only; no delivery fees, taxes or order guarantee."""

    revision: CartRevisionResponse
    items: tuple[CartLineResponse, ...]
    delivery_city: str | None
    default_budget_paise: int | None
    subtotal_paise: int | None
    over_default_budget: bool | None
    total_quantity: int
    has_blocked_items: bool
    issues: tuple[CartIssueResponse, ...]


class CartValidationResponse(CartOutput):
    """Catalog-based assessment, not a signed quote or confirmation."""

    cart: CartResponse
    snapshot_hash: SnapshotHash
    checked_at: datetime
    max_subtotal_paise: int | None
    snapshot_changed: bool | None
    issues: tuple[CartIssueResponse, ...]
    passed: bool
