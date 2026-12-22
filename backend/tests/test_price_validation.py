"""Tests for exact CSV and JSON financial parity."""

from decimal import Decimal

import pytest

from backend.app.datasets.price_validation import (
    PriceValidationError,
    verify_exact_prices,
)


@pytest.fixture
def records():
    return [
        {
            "id": "D001",
            "price": Decimal("149.99"),
        },
        {
            "id": "D002",
            "price": Decimal("250.00"),
        },
    ]


@pytest.mark.parametrize(
    "content",
    [
        "id,price\nD001,149.99\nD002,250.00\n",
        "id,price\nD002,250\nD001,149.990\n",
    ],
)
def test_matching_prices(tmp_path, records, content):
    path = tmp_path / "dishes.csv"
    path.write_text(content, encoding="utf-8")

    assert verify_exact_prices(records, path) == 2


@pytest.mark.parametrize(
    "content",
    [
        "id,price\nD001,149.98\nD002,250\n",
        "id,price\nD001,149.99\n",
        "id,price\nD001,149.99\nD003,250\n",
        "id,price\nD001,149.99\nD001,149.99\n",
        "id,price\nD001,149.991\nD002,250\n",
        "id,price\nD001,NaN\nD002,250\n",
        "id,price\nD001,Infinity\nD002,250\n",
        "id,price\nD001,-149.99\nD002,250\n",
        "id,price\nD001,invalid\nD002,250\n",
        "id,price\nD001,0\nD002,250\n",
        "id,price\nD001,\nD002,250\n",
        "id,cost\nD001,149.99\nD002,250\n",
        "",
    ],
)
def test_invalid_prices_rejected(tmp_path, records, content):
    path = tmp_path / "dishes.csv"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(PriceValidationError):
        verify_exact_prices(records, path)


def test_duplicate_json_id_rejected(tmp_path, records):
    path = tmp_path / "dishes.csv"

    path.write_text(
        "id,price\nD001,149.99\nD002,250\n",
        encoding="utf-8",
    )

    records.append(records[0].copy())

    with pytest.raises(
        PriceValidationError,
        match="Duplicate JSON",
    ):
        verify_exact_prices(records, path)
