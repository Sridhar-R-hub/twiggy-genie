"""Tests for safe dataset preparation and source integrity."""

from decimal import Decimal
from pathlib import Path

import pytest

from backend.app.datasets import preparation
from backend.app.datasets.discovery import REQUIRED_FILES
from backend.app.datasets.preparation import (
    DatasetPreparationError,
    fingerprint_files,
    load_exact_json,
    prepare_dataset,
)
from backend.app.datasets.transformation import (
    rupees_to_paise,
)


@pytest.fixture
def source_files(tmp_path):
    """Create synthetic files for fingerprint tests."""
    files = {}

    for name in REQUIRED_FILES:
        path = tmp_path / name
        path.write_text(
            f"Synthetic content: {name}",
            encoding="utf-8",
        )
        files[name] = path

    return files


def test_exact_decimal_parsing(tmp_path):
    path = tmp_path / "sample.json"

    path.write_text(
        '{"price": 149.99, "rating": 4.3}',
        encoding="utf-8",
    )

    result = load_exact_json(path)

    assert result["price"] == Decimal("149.99")
    assert result["rating"] == Decimal("4.3")
    assert isinstance(result["price"], Decimal)


def test_exact_money_conversion(tmp_path):
    path = tmp_path / "sample.json"

    path.write_text(
        '{"price": 92233720368547758.07}',
        encoding="utf-8",
    )

    result = load_exact_json(path)

    assert rupees_to_paise(result["price"]) == 9_223_372_036_854_775_807


def test_fractional_paise_not_lost(tmp_path):
    path = tmp_path / "sample.json"

    path.write_text(
        '{"price": 1.00000000000000001}',
        encoding="utf-8",
    )

    result = load_exact_json(path)

    assert result["price"] == Decimal("1.00000000000000001")

    with pytest.raises(ValueError):
        rupees_to_paise(result["price"])


def test_integer_values_preserved(tmp_path):
    path = tmp_path / "sample.json"

    path.write_text(
        '{"price": 250, "quantity": 2}',
        encoding="utf-8",
    )

    result = load_exact_json(path)

    assert result["price"] == 250
    assert isinstance(result["price"], int)
    assert result["quantity"] == 2


@pytest.mark.parametrize(
    "content",
    [
        '{"price": 100, "price": 200}',
        '{"dish": {"id": "D001", "id": "D002"}}',
        '[{"allergens": [], "allergens": ["dairy"]}]',
    ],
)
def test_duplicate_json_keys_rejected(tmp_path, content):
    path = tmp_path / "sample.json"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(
        DatasetPreparationError,
        match="Duplicate JSON",
    ):
        load_exact_json(path)


@pytest.mark.parametrize(
    "constant",
    ["NaN", "Infinity", "-Infinity"],
)
def test_nonstandard_numbers_rejected(tmp_path, constant):
    path = tmp_path / "sample.json"

    path.write_text(
        '{"price": ' + constant + "}",
        encoding="utf-8",
    )

    with pytest.raises(
        DatasetPreparationError,
        match="Non-standard",
    ):
        load_exact_json(path)


def test_boolean_and_null_preserved(tmp_path):
    path = tmp_path / "sample.json"

    path.write_text(
        '{"is_open": true, "value": null}',
        encoding="utf-8",
    )

    result = load_exact_json(path)

    assert result["is_open"] is True
    assert result["value"] is None


def test_unicode_preserved(tmp_path):
    path = tmp_path / "sample.json"

    path.write_text(
        '{"name": "ಮಸಾಲೆ ದೋಸೆ"}',
        encoding="utf-8",
    )

    result = load_exact_json(path)

    assert result["name"] == "ಮಸಾಲೆ ದೋಸೆ"


def test_utf8_bom_supported(tmp_path):
    path = tmp_path / "sample.json"

    path.write_text(
        '{"price": 19.99}',
        encoding="utf-8-sig",
    )

    result = load_exact_json(path)

    assert result["price"] == Decimal("19.99")


def test_fingerprint_structure(source_files):
    result = fingerprint_files(source_files)

    assert set(result) == set(REQUIRED_FILES)

    for name, entry in result.items():
        assert len(entry["sha256"]) == 64
        assert entry["bytes"] == (source_files[name].stat().st_size)
        assert "path" not in entry


def test_fingerprints_are_deterministic(source_files):
    assert fingerprint_files(source_files) == fingerprint_files(source_files)


def test_fingerprint_detects_changed_content(
    source_files,
):
    before = fingerprint_files(source_files)

    source_files["dishes.json"].write_text(
        "Modified content",
        encoding="utf-8",
    )

    after = fingerprint_files(source_files)

    assert before != after

    assert before["dishes.json"]["sha256"] != after["dishes.json"]["sha256"]


def test_fingerprint_detects_same_size_change(
    source_files,
):
    path = source_files["dishes.json"]

    path.write_bytes(b"AAAA")

    before = fingerprint_files(source_files)

    path.write_bytes(b"BBBB")

    after = fingerprint_files(source_files)

    assert before["dishes.json"]["bytes"] == after["dishes.json"]["bytes"]

    assert before["dishes.json"]["sha256"] != after["dishes.json"]["sha256"]


def test_fingerprints_ignore_file_location(source_files, tmp_path):
    second_directory = tmp_path / "second"
    second_directory.mkdir()

    copied = {}

    for name, path in source_files.items():
        destination = second_directory / name
        destination.write_bytes(path.read_bytes())
        copied[name] = destination

    assert fingerprint_files(source_files) == fingerprint_files(copied)


def test_source_change_during_snapshot_rejected(source_files, monkeypatch):
    original_copy = preparation.shutil.copyfile

    def modified_copy(source, destination):
        result = original_copy(source, destination)

        if Path(source).name == "dishes.json":
            Path(source).write_text(
                "Changed during snapshot",
                encoding="utf-8",
            )

        return result

    monkeypatch.setattr(
        preparation.shutil,
        "copyfile",
        modified_copy,
    )

    directory = source_files["README.md"].parent

    with pytest.raises(
        DatasetPreparationError,
        match="Source files changed",
    ):
        prepare_dataset(directory)


def test_copy_failure_is_handled(source_files, monkeypatch):
    def failed_copy(*args, **kwargs):
        raise OSError("Synthetic copy failure")

    monkeypatch.setattr(
        preparation.shutil,
        "copyfile",
        failed_copy,
    )

    directory = source_files["README.md"].parent

    with pytest.raises(
        DatasetPreparationError,
        match="Unable to prepare",
    ):
        prepare_dataset(directory)


def test_snapshot_corruption_rejected(source_files, monkeypatch):
    original_copy = preparation.shutil.copyfile

    def corrupt_copy(source, destination):
        result = original_copy(source, destination)

        if Path(source).name == "restaurants.json":
            Path(destination).write_text(
                "Corrupted snapshot",
                encoding="utf-8",
            )

        return result

    monkeypatch.setattr(
        preparation.shutil,
        "copyfile",
        corrupt_copy,
    )

    directory = source_files["README.md"].parent

    with pytest.raises(
        DatasetPreparationError,
        match="Source files changed",
    ):
        prepare_dataset(directory)
