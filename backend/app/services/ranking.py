"""Genie SmartRank: deterministic and explainable ranking."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType

from backend.app.schemas.catalog import (
    DishSummary,
    RestaurantSummary,
)

ZERO = Decimal("0")
ONE = Decimal("1")
MAX_RATING = Decimal("5")
PRICE_REFERENCE = Decimal("10000")
ETA_REFERENCE = Decimal("30")

RANKING_VERSION = "1.0.0"


class RankingMode(StrEnum):
    """Supported recommendation strategies."""

    LEGACY = "legacy"
    BALANCED = "balanced"
    BUDGET = "budget"
    EXPRESS = "express"
    QUALITY = "quality"


@dataclass(frozen=True, slots=True)
class RankingWeights:
    """Validated recommendation weights."""

    quality: Decimal
    affordability: Decimal
    speed: Decimal

    def __post_init__(self) -> None:
        weights = (
            self.quality,
            self.affordability,
            self.speed,
        )

        for weight in weights:
            if (
                not isinstance(weight, Decimal)
                or not weight.is_finite()
                or not ZERO <= weight <= ONE
            ):
                raise ValueError(
                    "Ranking weights must be finite decimals between zero and one."
                )

        if sum(weights, ZERO) != ONE:
            raise ValueError("Ranking weights must sum to one.")


RANKING_WEIGHTS = MappingProxyType(
    {
        RankingMode.LEGACY: RankingWeights(
            quality=Decimal("0.50"),
            affordability=Decimal("0.25"),
            speed=Decimal("0.25"),
        ),
        RankingMode.BALANCED: RankingWeights(
            quality=Decimal("0.40"),
            affordability=Decimal("0.30"),
            speed=Decimal("0.30"),
        ),
        RankingMode.BUDGET: RankingWeights(
            quality=Decimal("0.20"),
            affordability=Decimal("0.65"),
            speed=Decimal("0.15"),
        ),
        RankingMode.EXPRESS: RankingWeights(
            quality=Decimal("0.20"),
            affordability=Decimal("0.15"),
            speed=Decimal("0.65"),
        ),
        RankingMode.QUALITY: RankingWeights(
            quality=Decimal("0.70"),
            affordability=Decimal("0.15"),
            speed=Decimal("0.15"),
        ),
    }
)


@dataclass(frozen=True, slots=True)
class RankingResult:
    """Explainable recommendation score breakdown."""

    mode: RankingMode
    weights: RankingWeights

    quality_score: Decimal
    affordability_score: Decimal
    speed_score: Decimal

    total_score: Decimal

    reasons: tuple[str, ...]

    version: str = RANKING_VERSION

    @property
    def score_out_of_100(self) -> Decimal:
        """Convert normalized score into a 100-point scale."""
        return (self.total_score * Decimal("100")).quantize(Decimal("0.01"))


def resolve_ranking_mode(
    mode: RankingMode | str,
) -> RankingMode:
    """Validate the requested ranking strategy."""

    try:
        return RankingMode(mode)

    except (ValueError, TypeError):
        raise ValueError("Unsupported ranking mode.") from None


def select_ranking_mode(
    *,
    requested_mode: RankingMode | str | None = None,
    max_price_paise: int | None = None,
    max_eta_minutes: int | None = None,
) -> RankingMode:
    """Select a strategy using explicit customer constraints."""

    if requested_mode is not None:
        return resolve_ranking_mode(requested_mode)

    if max_price_paise is not None and (
        type(max_price_paise) is not int or max_price_paise < 0
    ):
        raise ValueError("Invalid maximum price.")

    if max_eta_minutes is not None and (
        type(max_eta_minutes) is not int or max_eta_minutes <= 0
    ):
        raise ValueError("Invalid maximum ETA.")

    budget_priority = max_price_paise is not None and max_price_paise <= 20000

    speed_priority = max_eta_minutes is not None and max_eta_minutes <= 30

    if budget_priority and speed_priority:
        return RankingMode.BALANCED

    if speed_priority:
        return RankingMode.EXPRESS

    if budget_priority:
        return RankingMode.BUDGET

    return RankingMode.BALANCED


def normalize_rating(
    rating: Decimal,
) -> Decimal:
    """Normalize a catalog rating into the zero-to-one range."""

    if (
        not isinstance(rating, Decimal)
        or not rating.is_finite()
        or not ZERO <= rating <= MAX_RATING
    ):
        raise ValueError("Invalid catalog rating.")

    return rating / MAX_RATING


def normalize_price(
    price_paise: int | None,
) -> Decimal:
    """Reward lower prices without dividing by zero."""

    if price_paise is None:
        return ZERO

    if type(price_paise) is not int or price_paise <= 0:
        raise ValueError("Invalid catalog price.")

    return PRICE_REFERENCE / (PRICE_REFERENCE + Decimal(price_paise))


def normalize_eta(
    eta_minutes: int | None,
) -> Decimal:
    """Reward shorter estimated delivery times."""

    if eta_minutes is None:
        return ZERO

    if type(eta_minutes) is not int or eta_minutes <= 0:
        raise ValueError("Invalid delivery estimate.")

    return ETA_REFERENCE / (ETA_REFERENCE + Decimal(eta_minutes))


def build_reasons(
    *,
    rating: Decimal,
    price_paise: int | None,
    eta_minutes: int | None,
    mode: RankingMode,
    price_is_minimum: bool = False,
    eta_is_preparation: bool = False,
) -> tuple[str, ...]:
    """Generate factual explanations from validated metadata."""

    reasons = [f"Catalog rating: {rating}/5."]

    if price_paise is not None:
        rupees = Decimal(price_paise) / Decimal("100")

        price_label = "Matching dishes start at" if price_is_minimum else "Dish price:"

        reasons.append(f"{price_label} INR {rupees:.2f}.")

    else:
        reasons.append("Price information unavailable.")

    if eta_minutes is not None:
        if eta_is_preparation:
            reasons.append(f"Preparation time: {eta_minutes} minutes.")
        else:
            reasons.append(f"Estimated delivery: {eta_minutes} minutes.")

    else:
        reasons.append("Delivery estimate unavailable.")

    reasons.append(f"Ranking strategy: {mode.value}.")

    return tuple(reasons)


def calculate_ranking(
    *,
    rating: Decimal,
    price_paise: int | None,
    eta_minutes: int | None,
    mode: RankingMode | str = RankingMode.BALANCED,
    price_is_minimum: bool = False,
    eta_is_preparation: bool = False,
) -> RankingResult:
    """Calculate a deterministic weighted score."""

    selected_mode = resolve_ranking_mode(mode)

    weights = RANKING_WEIGHTS[selected_mode]

    quality = normalize_rating(rating)

    affordability = normalize_price(price_paise)

    speed = normalize_eta(eta_minutes)

    total = (
        quality * weights.quality
        + affordability * weights.affordability
        + speed * weights.speed
    )

    return RankingResult(
        mode=selected_mode,
        weights=weights,
        quality_score=quality,
        affordability_score=affordability,
        speed_score=speed,
        total_score=total,
        reasons=build_reasons(
            rating=rating,
            price_paise=price_paise,
            eta_minutes=eta_minutes,
            mode=selected_mode,
            price_is_minimum=price_is_minimum,
            eta_is_preparation=eta_is_preparation,
        ),
    )


def rank_restaurant(
    restaurant: RestaurantSummary,
    *,
    mode: RankingMode | str = RankingMode.BALANCED,
) -> RankingResult:
    """Score a previously filtered restaurant."""

    estimate = restaurant.delivery_estimate

    return calculate_ranking(
        rating=restaurant.rating,
        price_paise=(restaurant.min_matching_price_paise),
        eta_minutes=(estimate.eta_minutes if estimate is not None else None),
        mode=mode,
        price_is_minimum=True,
    )


def rank_dish(
    dish: DishSummary,
    *,
    mode: RankingMode | str = RankingMode.BALANCED,
) -> RankingResult:
    """Score a previously filtered dish."""

    estimate = dish.delivery_estimate

    return calculate_ranking(
        rating=dish.rating,
        price_paise=dish.price_paise,
        eta_minutes=(
            estimate.eta_minutes if estimate is not None else dish.prep_minutes
        ),
        mode=mode,
        eta_is_preparation=estimate is None,
    )
