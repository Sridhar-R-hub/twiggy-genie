"""Transform validated dataset records into catalog-ready values."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

SOURCE_NAME = "twiggy_genie"
SOURCE_VERSION = "v1"

MAX_BIGINT = 9_223_372_036_854_775_807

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

VALID_VEG_TYPES = frozenset({"veg", "egg", "nonveg"})


class DatasetTransformationError(ValueError):
    """A dataset value cannot be safely transformed."""


@dataclass(frozen=True)
class TransformedCatalog:
    """Database-independent representation of the catalog."""

    restaurants: tuple[dict[str, Any], ...]
    dishes: tuple[dict[str, Any], ...]
    allergens: tuple[dict[str, Any], ...]
    dish_allergens: tuple[dict[str, Any], ...]
    intent_count: int

    @property
    def counts(self) -> dict[str, int]:
        """Return expected catalog record counts."""
        return {
            "restaurants": len(self.restaurants),
            "dishes": len(self.dishes),
            "allergens": len(self.allergens),
            "dish_allergens": len(self.dish_allergens),
            "intents": self.intent_count,
        }


def decimal_value(value: Any, field: str) -> Decimal:
    """Convert a finite numeric value without binary multiplication."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise DatasetTransformationError(f"{field} must be numeric.")

    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise DatasetTransformationError(f"{field} is not a valid number.") from exc

    if not number.is_finite():
        raise DatasetTransformationError(f"{field} must be finite.")

    return number


def rupees_to_paise(value: Any) -> int:
    """Convert positive rupee values into exact integer paise."""
    amount = decimal_value(value, "price")

    if amount <= 0:
        raise DatasetTransformationError("Price must be positive.")

    if amount > Decimal(MAX_BIGINT).scaleb(-2):
        raise DatasetTransformationError("Price exceeds PostgreSQL BIGINT capacity.")

    with localcontext() as context:
        context.prec = max(28, len(amount.as_tuple().digits) + 2)
        paise = amount * Decimal(100)

        if paise != paise.to_integral_value():
            raise DatasetTransformationError("Price contains fractional paise.")

    result = int(paise)

    if result <= 0 or result > MAX_BIGINT:
        raise DatasetTransformationError("Price is outside the supported range.")

    return result


def required_text(value: Any, field: str) -> str:
    """Validate text while preserving the original value."""
    if not isinstance(value, str) or not value.strip():
        raise DatasetTransformationError(f"{field} must be non-empty text.")

    if "\x00" in value:
        raise DatasetTransformationError(
            f"{field} contains an unsupported null character."
        )

    return value


def required_bool(value: Any, field: str) -> bool:
    """Reject non-boolean values."""
    if not isinstance(value, bool):
        raise DatasetTransformationError(f"{field} must be a boolean.")

    return value


def required_int(
    value: Any,
    field: str,
    *,
    minimum: int,
    maximum: int,
) -> int:
    """Validate an integer and its allowed range."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise DatasetTransformationError(f"{field} must be an integer.")

    if not minimum <= value <= maximum:
        raise DatasetTransformationError(
            f"{field} must be between {minimum} and {maximum}."
        )

    return value


def normalize_allergens(value: Any) -> tuple[str, ...]:
    """Validate canonical allergen IDs without guessing unknown values."""
    if not isinstance(value, list):
        raise DatasetTransformationError("Allergen metadata must be an explicit list.")

    normalized: set[str] = set()

    for item in value:
        if not isinstance(item, str):
            raise DatasetTransformationError("Allergen entries must be strings.")

        allergen = item.strip().lower()

        if allergen not in KNOWN_ALLERGENS:
            raise DatasetTransformationError("Unknown allergen identifier.")

        normalized.add(allergen)

    return tuple(sorted(normalized))


def coordinate(
    value: Any,
    field: str,
    *,
    minimum: int,
    maximum: int,
) -> float:
    """Validate geographic coordinates."""
    number = decimal_value(value, field)

    if not minimum <= number <= maximum:
        raise DatasetTransformationError(f"{field} is outside geographic bounds.")

    return float(number)


def transform_restaurant(
    record: dict[str, Any],
) -> dict[str, Any]:
    """Map a source restaurant to database column names."""
    return {
        "id": required_text(record.get("id"), "restaurant.id"),
        "name": required_text(record.get("name"), "restaurant.name"),
        "city": required_text(record.get("city"), "restaurant.city"),
        "cuisine": required_text(record.get("cuisine"), "restaurant.cuisine"),
        "description": required_text(
            record.get("description"), "restaurant.description"
        ),
        "latitude": coordinate(
            record.get("lat"),
            "latitude",
            minimum=-90,
            maximum=90,
        ),
        "longitude": coordinate(
            record.get("lng"),
            "longitude",
            minimum=-180,
            maximum=180,
        ),
        "rating": decimal_value(record.get("rating"), "rating"),
        "open_hours": required_text(record.get("open_hours"), "open_hours"),
        "is_open": required_bool(record.get("is_open"), "is_open"),
        "price_band": required_int(
            record.get("price_band"),
            "price_band",
            minimum=1,
            maximum=4,
        ),
    }


def transform_dish(
    record: dict[str, Any],
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Map a source dish and extract its allergen relationships."""
    veg_type = required_text(record.get("veg_type"), "veg_type")

    if veg_type not in VALID_VEG_TYPES:
        raise DatasetTransformationError("Unsupported dish dietary category.")

    allergens = normalize_allergens(record.get("allergens"))

    dish = {
        "id": required_text(record.get("id"), "dish.id"),
        "restaurant_id": required_text(record.get("restaurant_id"), "restaurant_id"),
        "name": required_text(record.get("name"), "dish.name"),
        "veg_type": veg_type,
        "jain_friendly": required_bool(record.get("jain_friendly"), "jain_friendly"),
        "spice_level": required_int(
            record.get("spice_level"),
            "spice_level",
            minimum=0,
            maximum=5,
        ),
        "price_paise": rupees_to_paise(record.get("price")),
        "prep_minutes": required_int(
            record.get("prep_minutes"),
            "prep_minutes",
            minimum=1,
            maximum=2_147_483_647,
        ),
        "rating": decimal_value(record.get("rating"), "rating"),
        "allergen_metadata_status": "known",
    }

    return dish, allergens


def transform_catalog(
    records: dict[str, Any],
) -> TransformedCatalog:
    """Transform validated records and enforce catalog relationships."""
    restaurants: list[dict[str, Any]] = []
    dishes: list[dict[str, Any]] = []
    mappings: list[dict[str, Any]] = []

    restaurant_ids: set[str] = set()
    dish_ids: set[str] = set()
    allergen_ids: set[str] = set()

    for name in ("restaurants", "dishes", "intents"):
        values = records.get(name)

        if not isinstance(values, list):
            raise DatasetTransformationError(f"{name} must be a list.")

        if any(not isinstance(row, dict) for row in values):
            raise DatasetTransformationError(f"{name} contains a non-object record.")

    if not records["restaurants"] or not records["dishes"]:
        raise DatasetTransformationError("The catalog cannot be empty.")

    for record in records["restaurants"]:
        restaurant = transform_restaurant(record)
        identifier = restaurant["id"]

        if identifier in restaurant_ids:
            raise DatasetTransformationError("Duplicate restaurant identifier.")

        restaurant_ids.add(identifier)
        restaurants.append(restaurant)

    for record in records["dishes"]:
        dish, allergens = transform_dish(record)
        identifier = dish["id"]

        if identifier in dish_ids:
            raise DatasetTransformationError("Duplicate dish identifier.")

        if dish["restaurant_id"] not in restaurant_ids:
            raise DatasetTransformationError("Dish references an unknown restaurant.")

        dish_ids.add(identifier)
        dishes.append(dish)

        for allergen in allergens:
            allergen_ids.add(allergen)

            mappings.append(
                {
                    "dish_id": identifier,
                    "allergen_id": allergen,
                }
            )

    return TransformedCatalog(
        restaurants=tuple(sorted(restaurants, key=lambda row: row["id"])),
        dishes=tuple(sorted(dishes, key=lambda row: row["id"])),
        allergens=tuple({"id": identifier} for identifier in sorted(allergen_ids)),
        dish_allergens=tuple(
            sorted(
                mappings,
                key=lambda row: (
                    row["dish_id"],
                    row["allergen_id"],
                ),
            )
        ),
        intent_count=len(records["intents"]),
    )


def build_manifest(
    fingerprints: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    """Create a deterministic manifest independent of local file paths."""
    from backend.app.datasets.discovery import REQUIRED_FILES

    if set(fingerprints) != set(REQUIRED_FILES):
        raise DatasetTransformationError(
            "Dataset manifest does not contain all required files."
        )

    files: dict[str, Any] = {}

    for filename in sorted(REQUIRED_FILES):
        entry = fingerprints[filename]

        if not isinstance(entry, dict):
            raise DatasetTransformationError("Invalid fingerprint entry.")

        digest = entry.get("sha256")
        size = entry.get("bytes")

        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise DatasetTransformationError("Invalid SHA-256 fingerprint.")

        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise DatasetTransformationError("Invalid source file size.")

        files[filename] = {
            "sha256": digest,
            "bytes": size,
        }

    manifest = {
        "manifest_version": 1,
        "source_name": SOURCE_NAME,
        "source_version": SOURCE_VERSION,
        "files": files,
    }

    encoded = json.dumps(
        manifest,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")

    manifest_hash = hashlib.sha256(encoded).hexdigest()

    return manifest, manifest_hash
