"""Small synthetic fixtures for dataset validation tests."""

import csv
import json
from pathlib import Path

from backend.app.datasets.discovery import REQUIRED_FILES, DatasetFiles

RESTAURANT = {
    "id": "R001",
    "name": "Test Kitchen",
    "city": "Bengaluru",
    "cuisine": "South Indian",
    "description": "Freshly prepared meals.",
    "lat": 12.9,
    "lng": 77.6,
    "rating": 4.2,
    "open_hours": "10:00-22:00",
    "is_open": True,
    "price_band": 2,
}
DISH = {
    "id": "D0001",
    "restaurant_id": "R001",
    "name": "Rice bowl",
    "veg_type": "veg",
    "jain_friendly": True,
    "spice_level": 2,
    "allergens": [],
    "price": 120,
    "prep_minutes": 15,
    "rating": 4.0,
}
INTENT = {
    "id": 1,
    "profile": {"diet": "veg", "allergens": [], "city": "Bengaluru"},
    "text": "Find a meal under 200.",
    "expect": {"confirm_before_order": True},
}


def _csv_value(value: object, field: str) -> str:
    if field == "allergens":
        return ";".join(value) if isinstance(value, list) else ""
    if isinstance(value, bool):
        return str(value)
    return str(value)


def write_bundle(
    directory: Path,
    *,
    restaurants: list[dict] | None = None,
    dishes: list[dict] | None = None,
    intents: list[dict] | None = None,
) -> DatasetFiles:
    """Write a small original-like JSON/CSV bundle into a temporary directory."""
    directory.mkdir(parents=True, exist_ok=True)
    restaurant_rows = restaurants if restaurants is not None else [RESTAURANT.copy()]
    dish_rows = dishes if dishes is not None else [DISH.copy()]
    intent_rows = intents if intents is not None else [INTENT.copy()]
    (directory / "README.md").write_text(
        "Dataset fixture: 1 restaurants, 1 dishes, 1 sample user requests. "
        "spice_level (1 to 5).",
        encoding="utf-8",
    )
    for name, rows in (
        ("restaurants", restaurant_rows),
        ("dishes", dish_rows),
        ("intents", intent_rows),
    ):
        (directory / f"{name}.json").write_text(json.dumps(rows), encoding="utf-8")
    for name, rows in (("restaurants", restaurant_rows), ("dishes", dish_rows)):
        headers = list(rows[0]) if rows else []
        with (directory / f"{name}.csv").open(
            "w", encoding="utf-8", newline=""
        ) as target:
            if headers:
                writer = csv.DictWriter(target, fieldnames=headers)
                writer.writeheader()
                for row in rows:
                    writer.writerow(
                        {key: _csv_value(value, key) for key, value in row.items()}
                    )
    return DatasetFiles(directory, {name: directory / name for name in REQUIRED_FILES})
