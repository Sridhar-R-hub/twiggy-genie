"""Deterministic restaurant availability evaluation."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from backend.app.schemas.catalog import RestaurantAvailability

RESTAURANT_TIMEZONE = ZoneInfo("Asia/Kolkata")

OPERATING_HOURS_PATTERN = re.compile(
    r"([01][0-9]|2[0-3]):([0-5][0-9])-"
    r"([01][0-9]|2[0-3]):([0-5][0-9])"
)

MINUTES_PER_DAY = 1440


class InvalidOperatingHoursError(ValueError):
    """Restaurant operating hours are missing or invalid."""


@dataclass(frozen=True, slots=True)
class OperatingHours:
    """Validated daily operating window."""

    opening_minute: int
    closing_minute: int

    def __post_init__(self) -> None:
        for value in (
            self.opening_minute,
            self.closing_minute,
        ):
            if type(value) is not int:
                raise InvalidOperatingHoursError("Operating minutes must be integers.")

            if not 0 <= value < MINUTES_PER_DAY:
                raise InvalidOperatingHoursError(
                    "Operating minutes are outside the valid range."
                )

        if self.opening_minute == self.closing_minute:
            raise InvalidOperatingHoursError(
                "Opening and closing times cannot be identical."
            )

    @property
    def crosses_midnight(self) -> bool:
        """Return whether the operating window crosses midnight."""
        return self.closing_minute < self.opening_minute

    def contains(self, minute: int) -> bool:
        """Check an inclusive-opening, exclusive-closing window."""
        if type(minute) is not int:
            raise ValueError("Minute must be an integer.")

        if not 0 <= minute < MINUTES_PER_DAY:
            raise ValueError("Minute must be between 0 and 1439.")

        if self.crosses_midnight:
            return minute >= self.opening_minute or minute < self.closing_minute

        return self.opening_minute <= minute < self.closing_minute


def parse_operating_hours(value: str) -> OperatingHours:
    """Parse a daily HH:MM-HH:MM operating window."""
    if not isinstance(value, str):
        raise InvalidOperatingHoursError("Operating hours must be text.")

    match = OPERATING_HOURS_PATTERN.fullmatch(value.strip())

    if match is None:
        raise InvalidOperatingHoursError("Operating hours must use HH:MM-HH:MM format.")

    opening_hour, opening_minute, closing_hour, closing_minute = (
        int(part) for part in match.groups()
    )

    return OperatingHours(
        opening_minute=opening_hour * 60 + opening_minute,
        closing_minute=closing_hour * 60 + closing_minute,
    )


def current_utc_time() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def to_restaurant_time(value: datetime) -> datetime:
    """Convert an aware timestamp into restaurant local time."""
    if not isinstance(value, datetime):
        raise TypeError("Expected a datetime instance.")

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timezone-aware datetime is required.")

    return value.astimezone(RESTAURANT_TIMEZONE)


def evaluate_restaurant_availability(
    *,
    is_open: bool,
    open_hours: str,
    now: datetime | None = None,
) -> RestaurantAvailability:
    """Determine effective restaurant availability.

    Catalog closure always takes priority over operating hours.
    Invalid schedules fail closed.

    The optional timestamp supports deterministic internal testing.
    Production callers should use the server clock.
    """
    timestamp = current_utc_time() if now is None else now
    local_time = to_restaurant_time(timestamp)

    if is_open is not True:
        return RestaurantAvailability(
            is_open=False,
            reason="catalog_closed",
        )

    try:
        operating_hours = parse_operating_hours(open_hours)
    except InvalidOperatingHoursError:
        return RestaurantAvailability(
            is_open=False,
            reason="invalid_operating_hours",
        )

    current_minute = local_time.hour * 60 + local_time.minute

    if not operating_hours.contains(current_minute):
        return RestaurantAvailability(
            is_open=False,
            reason="outside_operating_hours",
        )

    return RestaurantAvailability(
        is_open=True,
        reason="open",
    )
