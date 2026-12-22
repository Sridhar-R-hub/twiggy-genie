"""Prepare a validated and fingerprinted catalog before database writes."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from backend.app.datasets.analysis import analyze_records
from backend.app.datasets.discovery import (
    REQUIRED_FILES,
    discover_dataset,
    sha256_file,
)
from backend.app.datasets.price_validation import (
    verify_exact_prices,
)
from backend.app.datasets.transformation import (
    TransformedCatalog,
    build_manifest,
    transform_catalog,
)
from backend.app.datasets.validation import validate_datasets


class DatasetPreparationError(ValueError):
    """Dataset preparation failed before database ingestion."""


@dataclass(frozen=True)
class PreparedDataset:
    """Validated catalog and its source provenance."""

    catalog: TransformedCatalog
    manifest: dict[str, Any]
    manifest_hash: str
    warnings: tuple[str, ...]


def fingerprint_files(
    files: dict[str, Path],
) -> dict[str, Any]:
    """Calculate file fingerprints without absolute paths."""
    return {
        name: {
            "sha256": sha256_file(files[name]),
            "bytes": files[name].stat().st_size,
        }
        for name in sorted(REQUIRED_FILES)
    }


def reject_constant(value: str) -> None:
    """Reject non-standard JSON numeric constants."""
    raise DatasetPreparationError("Non-standard JSON numeric constant.")


def reject_duplicate_keys(
    pairs: list[tuple[str, Any]],
) -> dict[str, Any]:
    """Reject ambiguous JSON objects containing duplicate keys."""
    result: dict[str, Any] = {}

    for key, value in pairs:
        if key in result:
            raise DatasetPreparationError("Duplicate JSON object key.")

        result[key] = value

    return result


def load_exact_json(path: Path) -> Any:
    """Parse fractional numbers directly as Decimal values."""
    with path.open("r", encoding="utf-8-sig") as source:
        return json.load(
            source,
            parse_float=Decimal,
            parse_constant=reject_constant,
            object_pairs_hook=reject_duplicate_keys,
        )


def prepare_dataset(
    dataset_dir: str | Path | None = None,
) -> PreparedDataset:
    """Validate a private snapshot without connecting to PostgreSQL."""
    source = discover_dataset(dataset_dir)

    try:
        original = fingerprint_files(source.files)

        with TemporaryDirectory(prefix="twiggy-catalog-") as temporary:
            snapshot_dir = Path(temporary)

            for name in REQUIRED_FILES:
                shutil.copyfile(
                    source.files[name],
                    snapshot_dir / name,
                )

            snapshot = discover_dataset(snapshot_dir)

            copied = fingerprint_files(snapshot.files)
            current = fingerprint_files(source.files)

            if original != copied or original != current:
                raise DatasetPreparationError(
                    "Source files changed during snapshot creation."
                )

            records, _, validation, issues = validate_datasets(snapshot)

            if any(issue["severity"] == "critical" for issue in issues):
                raise DatasetPreparationError(
                    "Dataset schema or consistency validation failed."
                )

            _, analysis_issues = analyze_records(
                records["restaurants"],
                records["dishes"],
                records["intents"],
            )

            issues.extend(analysis_issues)

            if any(issue["severity"] == "critical" for issue in issues):
                raise DatasetPreparationError("Dataset integrity validation failed.")

            exact_records = {
                name: load_exact_json(snapshot.files[f"{name}.json"])
                for name in (
                    "restaurants",
                    "dishes",
                    "intents",
                )
            }

            # Verify exact CSV and JSON prices before transformation.
            verify_exact_prices(
                exact_records["dishes"],
                snapshot.files["dishes.csv"],
            )

            catalog = transform_catalog(exact_records)

            manifest, manifest_hash = build_manifest(validation["files"])

            expected_manifest, expected_hash = build_manifest(copied)

            if (
                manifest != expected_manifest
                or manifest_hash != expected_hash
                or fingerprint_files(snapshot.files) != copied
            ):
                raise DatasetPreparationError(
                    "Dataset snapshot integrity check failed."
                )

            warnings = tuple(
                sorted(
                    str(issue.get("code", "unknown_warning"))
                    for issue in issues
                    if issue["severity"] != "critical"
                )
            )

            return PreparedDataset(
                catalog=catalog,
                manifest=manifest,
                manifest_hash=manifest_hash,
                warnings=warnings,
            )

    except (
        OSError,
        UnicodeError,
        json.JSONDecodeError,
    ) as exc:
        raise DatasetPreparationError("Unable to prepare dataset snapshot.") from exc
