"""Tests for recursive, deterministic dataset discovery."""

import hashlib

import pytest

from backend.app.datasets.discovery import (
    DatasetDiscoveryError,
    discover_dataset,
    sha256_file,
)
from backend.tests.dataset_fixtures import write_bundle


def test_discovers_dataset_in_nested_raw_folder_independent_of_cwd(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    expected = project / "data" / "raw" / "archive" / "release"
    write_bundle(expected)
    monkeypatch.chdir(tmp_path)

    discovered = discover_dataset(project_root=project)

    assert discovered.directory == expected.resolve()
    assert set(discovered.files) == {
        "README.md",
        "restaurants.json",
        "restaurants.csv",
        "dishes.json",
        "dishes.csv",
        "intents.json",
    }


def test_explicit_dataset_directory_is_supported(tmp_path) -> None:
    location = tmp_path / "external-bundle"
    write_bundle(location)

    assert discover_dataset(location).directory == location.resolve()


def test_missing_files_produce_actionable_error(tmp_path) -> None:
    location = tmp_path / "partial"
    location.mkdir()
    (location / "restaurants.json").write_text("[]", encoding="utf-8")

    with pytest.raises(DatasetDiscoveryError, match="missing required file"):
        discover_dataset(location)


def test_ambiguous_complete_locations_are_rejected(tmp_path) -> None:
    project = tmp_path / "project"
    write_bundle(project / "data" / "raw" / "one")
    write_bundle(project / "data" / "raw" / "two")

    with pytest.raises(DatasetDiscoveryError, match="Multiple complete dataset"):
        discover_dataset(project_root=project)


def test_sha256_fingerprint_matches_standard_library(tmp_path) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    source = bundle.files["README.md"]

    assert sha256_file(source) == hashlib.sha256(source.read_bytes()).hexdigest()
