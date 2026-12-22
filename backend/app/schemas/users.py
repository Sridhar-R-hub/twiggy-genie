"""Profile, address, and evaluation-token schemas."""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Allergen = Literal["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"]


class ProfileResponse(BaseModel):
    user_id: UUID
    display_name: str | None
    diet: Diet | None
    city: str | None
    default_budget_paise: int | None
    allergens: list[str]


class ProfilePatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    diet: Diet | None = None
    city: str | None = Field(default=None, min_length=1, max_length=120)
    default_budget_paise: int | None = Field(default=None, ge=0, le=100_000_000)
    allergens: list[Allergen] | None = Field(
        default=None,
        max_length=7,
    )

    @model_validator(mode="after")
    def validate_allergens(self) -> "ProfilePatch":
        if "allergens" in self.model_fields_set:
            if self.allergens is None:
                raise ValueError("Allergens cannot be null.")

            if len(set(self.allergens)) != len(self.allergens):
                raise ValueError("Allergens must not contain duplicates.")

        return self


class AddressCreate(BaseModel):
    label: str | None = Field(default=None, max_length=80)
    address: str = Field(min_length=5, max_length=1000)
    city: str = Field(min_length=1, max_length=120)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    is_default: bool = False

    @model_validator(mode="after")
    def coordinates_are_a_pair(self) -> "AddressCreate":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Latitude and longitude must be supplied together.")
        return self


class AddressPatch(BaseModel):
    label: str | None = Field(default=None, max_length=80)
    address: str | None = Field(default=None, min_length=5, max_length=1000)
    city: str | None = Field(default=None, min_length=1, max_length=120)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    is_default: bool | None = None

    @model_validator(mode="after")
    def coordinates_are_a_pair(self) -> "AddressPatch":
        fields = self.model_fields_set

        if ("latitude" in fields) != ("longitude" in fields):
            raise ValueError("Latitude and longitude must be updated together.")

        if "latitude" in fields and (
            (self.latitude is None) != (self.longitude is None)
        ):
            raise ValueError(
                "Latitude and longitude must both be null or both be provided."
            )

        if self.address is None and "address" in fields:
            raise ValueError("Address cannot be null.")

        if self.city is None and "city" in fields:
            raise ValueError("City cannot be null.")

        if "is_default" in fields and self.is_default is None:
            raise ValueError("Default address status cannot be null.")

        return self


class AddressResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    label: str | None
    address: str
    city: str
    latitude: float | None
    longitude: float | None
    is_default: bool
    created_at: datetime
    updated_at: datetime


class EvaluationTokenRequest(BaseModel):
    diet: Diet
    allergens: list[Allergen] = Field(
        default_factory=list,
        max_length=7,
    )
    city: str = Field(min_length=1, max_length=120)
    budget: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=2,
    )

    @model_validator(mode="after")
    def allergens_are_unique(self) -> "EvaluationTokenRequest":
        if len(set(self.allergens)) != len(self.allergens):
            raise ValueError("Allergens must not contain duplicates.")
        return self


class EvaluationTokenResponse(BaseModel):
    token: str
