"""Strict, allowlisted contracts for simulated order checkout and tracking."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from backend.app.schemas.cart_api import CartRevisionRequest, SnapshotHash
from backend.app.services.orders import MAX_AMOUNT

Amount = Annotated[int, Field(strict=True, ge=1, le=MAX_AMOUNT)]
Budget = Annotated[int, Field(strict=True, ge=0, le=MAX_AMOUNT)]
Status = Literal[
    "placed", "accepted", "preparing", "out_for_delivery", "delivered", "cancelled"
]


class OrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PreviewRequest(OrderInput):
    expected: CartRevisionRequest
    max_total_paise: Budget | None = None


class QuoteReference(OrderInput):
    confirmation_id: UUID
    quote_hash: SnapshotHash
    total_paise: Amount


class ApprovalRequest(QuoteReference):
    confirmed: bool = Field(strict=True)
    stage: Literal["first", "additional"]
    password: SecretStr | None = Field(default=None, min_length=1, max_length=128)
    evaluation_acknowledged: bool = Field(default=False, strict=True)


class PlaceRequest(QuoteReference):
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")


class Destination(BaseModel):
    address_id: UUID | None
    address: str | None
    label: str | None
    city: str
    location_source: Literal["delivery_address", "city_center"]
    evaluation_city_only: bool


class ItemSnapshot(BaseModel):
    dish_id: str
    restaurant_id: str
    dish_name: str
    restaurant_name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    allergen_metadata_status: Literal["known", "unknown"]
    allergens: list[str]
    quantity: int
    unit_price_paise: int
    line_subtotal_paise: int


class PurchaseSnapshot(BaseModel):
    cart_id: UUID
    cart_version: int
    subtotal_paise: int
    delivery_fee_paise: int
    total_paise: int
    currency: Literal["INR"]
    destination: Destination
    items: list[ItemSnapshot]
    simulated: Literal[True]


class PreviewResponse(PurchaseSnapshot):
    confirmation_id: UUID
    quote_hash: SnapshotHash
    pricing_version: str
    max_total_paise: int | None
    over_default_budget: bool | None
    requires_additional_approval: bool
    eta_minutes: int
    created_at: datetime
    expires_at: datetime
    approved_at: datetime | None
    additional_approved_at: datetime | None


class EventResponse(BaseModel):
    sequence: int
    previous_status: Status | None
    new_status: Status
    occurred_at: datetime


class OrderResponse(PurchaseSnapshot):
    id: UUID
    status: Status
    created_at: datetime
    updated_at: datetime
    estimated_delivery_at: datetime
    events: list[EventResponse]
