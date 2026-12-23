"""Genie Guardian: deterministic food safety enforcement."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TypeVar

from backend.app.schemas.catalog import FoodFilters

DIET_PRIORITY = {
    "nonveg": 0,
    "eggetarian": 1,
    "veg": 2,
    "jain": 3,
}

VALID_VEG_TYPES = frozenset({"veg", "egg", "nonveg"})

KNOWN_ALLERGENS = frozenset(
    {
        "dairy",
        "gluten",
        "soy",
        "peanut",
        "tree_nut",
        "egg",
        "shellfish",
    }
)

FilterType = TypeVar(
    "FilterType",
    bound=FoodFilters,
)


class FoodSafetyError(ValueError):
    """Invalid or unsupported food safety information."""


def normalize_diet(
    diet: str | None,
) -> str | None:
    """Normalize a supported dietary restriction."""
    if diet is None:
        return None

    if not isinstance(diet, str):
        raise FoodSafetyError("Diet must be a string.")

    normalized = diet.strip().lower()

    if normalized not in DIET_PRIORITY:
        raise FoodSafetyError("Unsupported dietary restriction.")

    return normalized


def normalize_allergens(
    allergens: Iterable[str],
) -> frozenset[str]:
    """Validate and normalize declared allergens."""
    if allergens is None or isinstance(
        allergens,
        (str, bytes),
    ):
        raise FoodSafetyError("Allergens must be a collection.")

    try:
        iterator = iter(allergens)
    except TypeError:
        raise FoodSafetyError("Allergens must be iterable.") from None

    normalized = set()

    for allergen in iterator:
        if not isinstance(allergen, str):
            raise FoodSafetyError("Invalid allergen value.")

        value = allergen.strip().lower()

        if value not in KNOWN_ALLERGENS:
            raise FoodSafetyError("Unsupported allergen.")

        normalized.add(value)

    return frozenset(normalized)


@dataclass(frozen=True, slots=True)
class SafetyPreferences:
    """Validated dietary and allergen restrictions."""

    diet: str | None = None
    allergens: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "diet",
            normalize_diet(self.diet),
        )

        object.__setattr__(
            self,
            "allergens",
            normalize_allergens(self.allergens),
        )


@dataclass(frozen=True, slots=True)
class SafetyViolation:
    """Machine-readable safety rejection."""

    code: str
    message: str
    allergens: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SafetyDecision:
    """Result of deterministic food safety validation."""

    violations: tuple[SafetyViolation, ...] = ()

    @property
    def allowed(self) -> bool:
        return not self.violations

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(violation.code for violation in self.violations)


def merge_preferences(
    stored: SafetyPreferences,
    requested: SafetyPreferences,
) -> SafetyPreferences:
    """Combine restrictions without weakening stored safety."""
    diets = [
        diet
        for diet in (
            stored.diet,
            requested.diet,
        )
        if diet is not None
    ]

    effective_diet = (
        max(
            diets,
            key=DIET_PRIORITY.__getitem__,
        )
        if diets
        else None
    )

    return SafetyPreferences(
        diet=effective_diet,
        allergens=(stored.allergens | requested.allergens),
    )


def enforce_food_filters(
    query: FilterType,
    *,
    stored: SafetyPreferences,
) -> FilterType:
    """Return a validated query with effective restrictions."""
    requested = SafetyPreferences(
        diet=query.diet,
        allergens=frozenset(query.exclude_allergens),
    )

    effective = merge_preferences(
        stored,
        requested,
    )

    payload = query.model_dump()

    payload["diet"] = effective.diet

    payload["exclude_allergens"] = sorted(effective.allergens)

    return type(query).model_validate(payload)


def is_diet_compatible(
    *,
    diet: str | None,
    veg_type: str,
    jain_friendly: bool,
) -> bool:
    """Evaluate dietary compatibility."""
    normalized_diet = normalize_diet(diet)

    if (
        not isinstance(veg_type, str)
        or veg_type not in VALID_VEG_TYPES
        or type(jain_friendly) is not bool
    ):
        return False

    if normalized_diet in (None, "nonveg"):
        return True

    if normalized_diet == "veg":
        return veg_type == "veg"

    if normalized_diet == "jain":
        return veg_type == "veg" and jain_friendly

    if normalized_diet == "eggetarian":
        return veg_type in ("veg", "egg")

    return False


def evaluate_food_safety(
    *,
    preferences: SafetyPreferences,
    veg_type: str,
    jain_friendly: bool,
    allergens: Iterable[str],
    allergen_metadata_status: str,
) -> SafetyDecision:
    """Validate a dish against effective safety restrictions."""
    violations: list[SafetyViolation] = []

    valid_diet_metadata = (
        isinstance(veg_type, str)
        and veg_type in VALID_VEG_TYPES
        and type(jain_friendly) is bool
    )

    if not valid_diet_metadata:
        violations.append(
            SafetyViolation(
                code="INVALID_DIET_METADATA",
                message=("The dish has invalid dietary metadata."),
            )
        )

    elif not is_diet_compatible(
        diet=preferences.diet,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
    ):
        violations.append(
            SafetyViolation(
                code="DIET_VIOLATION",
                message=("The dish conflicts with your dietary restrictions."),
            )
        )

    if allergen_metadata_status not in (
        "known",
        "unknown",
    ):
        violations.append(
            SafetyViolation(
                code="INVALID_ALLERGEN_METADATA",
                message=("The dish has invalid allergen metadata."),
            )
        )

    elif allergen_metadata_status == "unknown" and preferences.allergens:
        violations.append(
            SafetyViolation(
                code="UNKNOWN_ALLERGEN_METADATA",
                message=(
                    "Allergen information is insufficient to verify compatibility."
                ),
            )
        )

    try:
        declared_allergens = normalize_allergens(allergens)

    except FoodSafetyError:
        violations.append(
            SafetyViolation(
                code="INVALID_ALLERGEN_DATA",
                message=("The declared allergen data is invalid."),
            )
        )

        return SafetyDecision(violations=tuple(violations))

    conflicts = tuple(sorted(preferences.allergens & declared_allergens))

    if conflicts:
        violations.append(
            SafetyViolation(
                code="ALLERGEN_VIOLATION",
                message=("The dish contains a declared restricted allergen."),
                allergens=conflicts,
            )
        )

    return SafetyDecision(violations=tuple(violations))
