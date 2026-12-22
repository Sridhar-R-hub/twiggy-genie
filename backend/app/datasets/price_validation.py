"""Exact financial parity checks between JSON and CSV."""

import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path

from backend.app.datasets.transformation import (
    rupees_to_paise,
)


class PriceValidationError(ValueError):
    """Raised when source prices are inconsistent."""


def verify_exact_prices(
    json_records: list[dict],
    csv_path: Path,
) -> int:
    json_prices = {}

    for record in json_records:
        dish_id = record["id"]

        if dish_id in json_prices:
            raise PriceValidationError(f"Duplicate JSON dish ID: {dish_id}")

        json_prices[dish_id] = rupees_to_paise(record["price"])

    csv_prices = {}

    with csv_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        reader = csv.DictReader(file, strict=True)

        if not reader.fieldnames:
            raise PriceValidationError("Missing CSV headers.")

        if not {"id", "price"}.issubset(reader.fieldnames):
            raise PriceValidationError("Missing required CSV columns.")

        for row in reader:
            dish_id = row["id"]

            if not dish_id:
                raise PriceValidationError("Missing CSV dish ID.")

            if dish_id in csv_prices:
                raise PriceValidationError(f"Duplicate CSV dish ID: {dish_id}")

            try:
                price = Decimal(row["price"])

                csv_prices[dish_id] = rupees_to_paise(price)

            except (
                InvalidOperation,
                ValueError,
                TypeError,
            ):
                raise PriceValidationError(f"Invalid CSV price: {dish_id}") from None

    if json_prices.keys() != csv_prices.keys():
        raise PriceValidationError("CSV and JSON dish IDs differ.")

    for dish_id, price in json_prices.items():
        if csv_prices[dish_id] != price:
            raise PriceValidationError(f"Price mismatch: {dish_id}")

    return len(json_prices)
