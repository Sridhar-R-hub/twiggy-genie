"""Resolve discovery locations using authenticated address ownership."""

from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.exceptions import ApplicationError
from backend.app.models import Address, Profile
from backend.app.services.geospatial import (
    LocationResolutionError,
    ResolvedLocation,
    normalize_city,
    resolve_delivery_location,
)


def resolve_catalog_location(
    session: Session,
    *,
    user_id: UUID,
    city: str | None,
    address_id: UUID | None,
) -> ResolvedLocation:
    """Prefer an explicit owned address, then a compatible default address.

    Without an explicit city or address, use the default address city,
    otherwise the stored profile city. Coordinates are never accepted from
    discovery query parameters, and no address from another user is loaded.
    """
    try:
        requested_city = normalize_city(city) if city is not None else None

        if address_id is not None:
            address = session.scalar(
                select(Address).where(
                    Address.id == address_id,
                    Address.user_id == user_id,
                )
            )
            if address is None:
                raise ApplicationError(
                    "Address not found.",
                    status_code=404,
                    code="address_not_found",
                )

            address_city = normalize_city(address.city)
            if requested_city is not None and requested_city != address_city:
                raise ApplicationError(
                    "Selected address and discovery city disagree.",
                    status_code=422,
                    code="delivery_city_mismatch",
                )

            return _resolve_address(address, address_city)

        default = session.scalar(
            select(Address).where(
                Address.user_id == user_id,
                Address.is_default.is_(True),
            )
        )

        if default is not None:
            if requested_city is None:
                return _resolve_address(default, normalize_city(default.city))

            try:
                default_city = normalize_city(default.city)
            except LocationResolutionError:
                default_city = None

            if default_city == requested_city:
                return _resolve_address(default, requested_city)

        if requested_city is not None:
            return resolve_delivery_location(city=requested_city)

        profile = session.get(Profile, user_id)
        if profile is None:
            raise ApplicationError(
                "Complete your profile before discovering restaurants.",
                status_code=409,
                code="profile_required",
            )
        if profile.city is None:
            raise ApplicationError(
                "Choose a city or delivery address.",
                status_code=422,
                code="delivery_location_required",
            )

        return resolve_delivery_location(city=profile.city)

    except (LocationResolutionError, ValidationError):
        raise ApplicationError(
            "The delivery location is not supported or is invalid.",
            status_code=422,
            code="invalid_delivery_location",
        ) from None


def _resolve_address(address: Address, city: str) -> ResolvedLocation:
    """Use verified address coordinates, or a labeled city-center estimate."""
    return resolve_delivery_location(
        city=city,
        address_city=address.city,
        latitude=address.latitude,
        longitude=address.longitude,
    )
