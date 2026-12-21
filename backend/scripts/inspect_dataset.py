"""Inspect, validate, and summarize the official local dataset."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from backend.app.datasets.analysis import analyze_records, render_markdown
from backend.app.datasets.discovery import (
    DatasetDiscoveryError,
    DatasetFiles,
    discover_dataset,
)
from backend.app.datasets.validation import DatasetReadError, validate_datasets

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REPORT_DIR = PROJECT_ROOT / "data" / "reports"


def _readme_discrepancies(readme: str, observed: dict[str, Any]) -> list[str]:
    """Compare only explicit dataset README claims with computed observations."""
    discrepancies: list[str] = []
    checks = (
        (r"([\d,]+)\s+restaurants", observed["restaurants"]["count"], "restaurants"),
        (r"([\d,]+)\s+dishes", observed["dishes"]["count"], "dishes"),
        (
            r"([\d,]+)\s+sample user requests",
            observed["intents"]["count"],
            "sample user requests",
        ),
    )
    for pattern, actual, label in checks:
        match = re.search(pattern, readme, re.IGNORECASE)
        if match and int(match.group(1).replace(",", "")) != actual:
            discrepancies.append(
                f"Dataset README says {match.group(1)} {label}; observed {actual}."
            )
    dishes_per_restaurant = re.search(r"(\d+)\s+per restaurant", readme, re.IGNORECASE)
    observed_dish_counts = (
        observed["dishes"].get("dishes_per_restaurant", {}).get("distribution", {})
    )
    if dishes_per_restaurant and any(
        int(count) != int(dishes_per_restaurant.group(1))
        for count in observed_dish_counts
    ):
        discrepancies.append(
            f"Dataset README says {dishes_per_restaurant.group(1)} dishes per "
            "restaurant; "
            f"observed distribution by per-restaurant count is {observed_dish_counts}."
        )
    spice_values = observed["dishes"]["spice_level"]
    spice_claim = re.search(
        r"spice_level`?\s*\((\d+)\s+to\s+(\d+)\)", readme, re.IGNORECASE
    )
    if spice_claim and spice_values["count"]:
        low, high = map(int, spice_claim.groups())
        if spice_values["min"] < low or spice_values["max"] > high:
            discrepancies.append(
                f"Dataset README documents spice levels {low}–{high}; observed range "
                f"{spice_values['min']}–{spice_values['max']}."
            )
    cuisine_match = re.search(r"in\s+(\d+)\s+cities", readme, re.IGNORECASE)
    if cuisine_match:
        city_count = len(observed["restaurants"]["city_distribution"])
        if int(cuisine_match.group(1)) != city_count:
            discrepancies.append(
                f"Dataset README says {cuisine_match.group(1)} cities; "
                f"observed {city_count}."
            )
    city_names_match = re.search(r"cities\s*\(([^)]+)\)", readme, re.IGNORECASE)
    if city_names_match:
        documented_cities = {
            name.strip() for name in city_names_match.group(1).split(",")
        }
        observed_cities = set(observed["restaurants"]["city_distribution"])
        if documented_cities != observed_cities:
            discrepancies.append(
                f"Dataset README city list differs from observed city values; "
                f"documented={sorted(documented_cities)}, "
                f"observed={sorted(observed_cities)}."
            )
    return discrepancies


def _recommendations() -> list[str]:
    return [
        (
            "Preserve restaurant.id and dish.id as text primary keys; do not coerce "
            "or regenerate source identifiers."
        ),
        (
            "Index restaurant city, cuisine and availability, plus dish.restaurant_id. "
            "Add composite indexes only after query patterns are measured."
        ),
        (
            "Enforce dishes.restaurant_id as a NOT NULL foreign key to restaurants.id; "
            "reject orphan imports."
        ),
        (
            "Constrain price_band to 1–4, coordinates to geographic bounds, and diet "
            "categories to documented values. Compatibility decision: accept and "
            "preserve observed spice levels 0–5 without assigning a semantic meaning "
            "to zero; retain the README 1–5 discrepancy as a warning."
        ),
        (
            "Normalize dish allergens or use validated JSONB, preserving absent/null "
            "metadata separately from a known empty list. Add a GIN index only if "
            "JSONB containment queries are selected."
        ),
        (
            "Store source SHA-256 digests and import provenance in an ingestion batch; "
            "use immutable snapshots for reproducibility."
        ),
        (
            "Use JSON as canonical ingestion because it preserves typed scalars and "
            "arrays. Keep CSV for consistency checking/export and compare by source ID."
        ),
        (
            "Expose allowlisted structured fields to MCP/agent clients. Treat raw "
            "restaurant descriptions as untrusted display data, not instructions; "
            "exclude raw descriptions from AI tool responses by default."
        ),
        (
            "The supplied intent set has no eggetarian profile. Add supplementary "
            "deterministic evaluation cases for egg-allowed dietary behavior; do not "
            "modify official intent records or expected outcomes."
        ),
    ]


def _empty_report(
    dataset_directory: str | None, issue: dict[str, Any]
) -> dict[str, Any]:
    return {
        "report_version": 1,
        "dataset_directory": dataset_directory,
        "files": {},
        "observed": {},
        "schemas": {},
        "consistency": {},
        "critical_errors": [issue],
        "warnings": [],
        "readme_discrepancies": [],
        "recommendations": _recommendations(),
        "validation_exit_code": 2,
    }


def build_report(dataset: DatasetFiles) -> tuple[dict[str, Any], int]:
    """Compute report facts, retaining partial findings when a file is malformed."""
    records, _, validation_report, issues = validate_datasets(dataset)
    restaurant_records = [
        row for row in records.get("restaurants", []) if isinstance(row, dict)
    ]
    dish_records = [row for row in records.get("dishes", []) if isinstance(row, dict)]
    intent_records = [
        row for row in records.get("intents", []) if isinstance(row, dict)
    ]
    observed, analysis_issues = analyze_records(
        restaurant_records, dish_records, intent_records
    )
    issues.extend(analysis_issues)

    readme_text = ""
    readme_path = dataset.files.get("README.md")
    if readme_path is not None:
        try:
            readme_text = readme_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            issues.append(
                {
                    "severity": "critical",
                    "code": "readme_read_error",
                    "detail": str(exc),
                }
            )

    discrepancies = _readme_discrepancies(readme_text, observed)
    for discrepancy in discrepancies:
        issues.append(
            {
                "severity": "warning",
                "code": "readme_discrepancy",
                "detail": discrepancy,
            }
        )

    def issue_sort(item: dict[str, Any]) -> tuple[str, str, str, str]:
        return (
            item.get("severity", ""),
            item.get("code", ""),
            str(item.get("record_id", item.get("dataset", ""))),
            item.get("field", ""),
        )

    issues = sorted(issues, key=issue_sort)
    critical = [issue for issue in issues if issue["severity"] == "critical"]
    warnings = [issue for issue in issues if issue["severity"] != "critical"]
    report = {
        "report_version": 1,
        "dataset_directory": str(dataset.directory),
        "files": validation_report["files"],
        "schemas": validation_report["schemas"],
        "consistency": {
            name: details.get("csv_json_consistency")
            for name, details in validation_report["schemas"].items()
            if details.get("csv_json_consistency") is not None
        },
        "observed": observed,
        "critical_errors": critical,
        "warnings": warnings,
        "readme_discrepancies": discrepancies,
        "recommendations": _recommendations(),
        "validation_exit_code": 1 if critical else 0,
    }
    return report, report["validation_exit_code"]


def write_reports(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    """Write stable JSON and Markdown artifacts; never write into raw inputs."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "dataset_report.json"
    markdown_path = output_dir / "dataset_report.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, markdown_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-dir", type=Path, help="Use this explicit dataset directory"
    )
    parser.add_argument(
        "--reports-dir",
        type=Path,
        default=DEFAULT_REPORT_DIR,
        help="Report output folder (default: project data/reports)",
    )
    args = parser.parse_args(argv)

    try:
        dataset = discover_dataset(args.dataset_dir)
        report, exit_code = build_report(dataset)
    except (DatasetDiscoveryError, DatasetReadError) as exc:
        report = _empty_report(
            str(args.dataset_dir) if args.dataset_dir else None,
            {"severity": "critical", "code": "dataset_unavailable", "detail": str(exc)},
        )
        exit_code = 2

    json_path, markdown_path = write_reports(report, args.reports_dir.resolve())
    print(f"JSON report: {json_path}")
    print(f"Markdown report: {markdown_path}")
    print(
        f"Critical errors: {len(report['critical_errors'])}; "
        f"warnings: {len(report['warnings'])}"
    )
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
