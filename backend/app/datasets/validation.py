"""Safe loaders and schema/integrity checks for the official flat-file inputs."""

from __future__ import annotations

import csv
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

from backend.app.datasets.discovery import DatasetFiles, sha256_file

RESTAURANT_FIELDS = {
    "id",
    "name",
    "city",
    "cuisine",
    "description",
    "lat",
    "lng",
    "rating",
    "open_hours",
    "is_open",
    "price_band",
}
DISH_FIELDS = {
    "id",
    "restaurant_id",
    "name",
    "veg_type",
    "jain_friendly",
    "spice_level",
    "allergens",
    "price",
    "prep_minutes",
    "rating",
}
INTENT_FIELDS = {"id", "profile", "text", "expect"}
EXPECTED_FIELDS = {
    "restaurants": RESTAURANT_FIELDS,
    "dishes": DISH_FIELDS,
    "intents": INTENT_FIELDS,
}


class DatasetReadError(ValueError):
    """A required dataset asset could not be decoded or parsed safely."""


def load_json(path: Path) -> Any:
    """Decode JSON using the standard parser and report actionable failures."""

    def reject_nonstandard_constant(value: str) -> None:
        raise ValueError(f"Non-standard JSON numeric constant: {value}")

    def parse_finite_float(value: str) -> float:
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"Non-finite JSON number: {value}")
        return number

    try:
        with path.open("r", encoding="utf-8-sig") as source:
            return json.load(
                source,
                parse_constant=reject_nonstandard_constant,
                parse_float=parse_finite_float,
            )
    except (OSError, UnicodeError, ValueError) as exc:
        raise DatasetReadError(f"Cannot read valid JSON from {path}: {exc}") from exc


def load_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Read CSV records with headers, preserving cell text for safe normalization."""
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source, strict=True)
            if reader.fieldnames is None:
                raise DatasetReadError(f"CSV file has no header row: {path}")
            headers = list(reader.fieldnames)
            if len(headers) != len(set(headers)):
                raise DatasetReadError(f"CSV file has duplicate column names: {path}")
            records: list[dict[str, str]] = []
            for row_number, row in enumerate(reader, start=2):
                if None in row:
                    raise DatasetReadError(
                        f"CSV row {row_number} in {path} has more cells than headers"
                    )
                records.append({key: value or "" for key, value in row.items()})
            return headers, records
    except DatasetReadError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise DatasetReadError(f"Cannot read valid CSV from {path}: {exc}") from exc


def type_name(value: Any) -> str:
    """Return a stable JSON-style type label (excluding bool from integer)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def field_inventory(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Summarize nested field types, nulls and blank strings across records."""
    inventory: dict[str, dict[str, Any]] = {}
    container_counts: Counter[str] = Counter()

    def record_value(path: str, value: Any) -> None:
        entry = inventory.setdefault(
            path,
            {"types": set(), "present": 0, "null_count": 0, "empty_string_count": 0},
        )
        entry["types"].add(type_name(value))
        entry["present"] += 1
        if value is None:
            entry["null_count"] += 1
        elif isinstance(value, str) and not value.strip():
            entry["empty_string_count"] += 1
        elif isinstance(value, dict):
            container_counts[path] += 1
            for key, child in value.items():
                record_value(f"{path}.{key}", child)
        elif isinstance(value, list):
            container_counts[path] += 1
            for child in value:
                record_value(f"{path}[]", child)

    for record in records:
        for key, value in record.items():
            record_value(key, value)
    count = len(records)

    def missing_count(path: str, present: int) -> int | None:
        if "[]" in path:
            return None
        if "." not in path:
            return count - present
        parent = path.rpartition(".")[0]
        return max(container_counts[parent] - present, 0)

    return {
        key: {
            "types": sorted(value["types"]),
            "present": value["present"],
            "missing": missing_count(key, value["present"]),
            "null_count": value["null_count"],
            "empty_string_count": value["empty_string_count"],
        }
        for key, value in sorted(inventory.items())
    }


def _expected_type(dataset: str, field: str, value: Any) -> bool:
    if value is None:
        return True
    if dataset == "restaurants":
        expected = {
            "id": str,
            "name": str,
            "city": str,
            "cuisine": str,
            "description": str,
            "lat": (int, float),
            "lng": (int, float),
            "rating": (int, float),
            "open_hours": str,
            "is_open": bool,
            "price_band": int,
        }
    elif dataset == "dishes":
        expected = {
            "id": str,
            "restaurant_id": str,
            "name": str,
            "veg_type": str,
            "jain_friendly": bool,
            "spice_level": int,
            "allergens": list,
            "price": (int, float),
            "prep_minutes": int,
            "rating": (int, float),
        }
    else:
        expected = {"id": int, "profile": dict, "text": str, "expect": dict}
    target = expected.get(field)
    return (
        target is not None
        and isinstance(value, target)
        and not (isinstance(value, bool) and (target is int or target == (int, float)))
    )


def inspect_record_schema(
    dataset: str, records: list[Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Inventory schema and report required-field/type/unexpected-field defects."""
    expected = EXPECTED_FIELDS[dataset]
    object_records = [record for record in records if isinstance(record, dict)]
    issues: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            issues.append(
                {
                    "severity": "critical",
                    "code": "record_not_object",
                    "dataset": dataset,
                    "record_index": index,
                }
            )
            continue
        for field in sorted(expected - record.keys()):
            issues.append(
                {
                    "severity": "critical",
                    "code": "missing_required_field",
                    "dataset": dataset,
                    "record_index": index,
                    "field": field,
                }
            )
        for field in sorted(record.keys() - expected):
            issues.append(
                {
                    "severity": "warning",
                    "code": "unexpected_field",
                    "dataset": dataset,
                    "record_index": index,
                    "field": field,
                }
            )
        for field in sorted(expected & record.keys()):
            value = record[field]
            if value is None or (isinstance(value, str) and not value.strip()):
                issues.append(
                    {
                        "severity": "critical",
                        "code": "empty_required_value",
                        "dataset": dataset,
                        "record_index": index,
                        "field": field,
                    }
                )
            elif not _expected_type(dataset, field, value):
                issues.append(
                    {
                        "severity": "critical",
                        "code": "invalid_field_type",
                        "dataset": dataset,
                        "record_index": index,
                        "field": field,
                        "observed_type": type_name(value),
                    }
                )
        if dataset == "intents":
            profile = record.get("profile")
            if isinstance(profile, dict):
                for field in ("diet", "allergens", "city"):
                    if (
                        field not in profile
                        or profile[field] is None
                        or profile[field] == ""
                    ):
                        issues.append(
                            {
                                "severity": "critical",
                                "code": "missing_profile_field",
                                "dataset": dataset,
                                "record_index": index,
                                "field": field,
                            }
                        )
                diet = profile.get("diet")
                if not isinstance(diet, str) or diet not in {
                    "veg",
                    "jain",
                    "eggetarian",
                    "nonveg",
                }:
                    issues.append(
                        {
                            "severity": "critical",
                            "code": "invalid_profile_diet",
                            "dataset": dataset,
                            "record_index": index,
                        }
                    )
                if "allergens" in profile and not isinstance(
                    profile["allergens"], list
                ):
                    issues.append(
                        {
                            "severity": "critical",
                            "code": "invalid_profile_allergens",
                            "dataset": dataset,
                            "record_index": index,
                        }
                    )
                elif isinstance(profile.get("allergens"), list) and any(
                    not isinstance(value, str) or not value.strip()
                    for value in profile["allergens"]
                ):
                    issues.append(
                        {
                            "severity": "critical",
                            "code": "invalid_profile_allergen_entry",
                            "dataset": dataset,
                            "record_index": index,
                        }
                    )
                budget = profile.get("budget")
                if budget is not None and (
                    not isinstance(budget, (int, float)) or isinstance(budget, bool)
                ):
                    issues.append(
                        {
                            "severity": "critical",
                            "code": "invalid_profile_budget",
                            "dataset": dataset,
                            "record_index": index,
                        }
                    )
    fields = (
        sorted(set().union(*(record.keys() for record in object_records)))
        if object_records
        else []
    )
    inventory = field_inventory(object_records)
    for field in expected:
        inventory.setdefault(
            field,
            {
                "types": [],
                "present": 0,
                "missing": len(records),
                "null_count": 0,
                "empty_string_count": 0,
            },
        )
    if dataset == "intents":
        profile_count = sum(
            isinstance(record.get("profile"), dict) for record in object_records
        )
        inventory.setdefault(
            "profile.budget",
            {
                "types": [],
                "present": 0,
                "missing": profile_count,
                "null_count": 0,
                "empty_string_count": 0,
            },
        )
    return {
        "top_level_type": "array",
        "record_count": len(records),
        "object_record_count": len(object_records),
        "required_fields_from_readme": sorted(expected),
        "optional_fields_observed_or_inferred": ["profile.budget"]
        if dataset == "intents"
        else [],
        "field_names": fields,
        "field_inventory": inventory,
    }, issues


def json_csv_value(dataset: str, field: str, value: Any, *, from_csv: bool) -> Any:
    """Normalize documented JSON/CSV scalar and collection representations safely."""
    if not from_csv:
        return value
    if not isinstance(value, str):
        return value
    text = value.strip()
    if dataset == "dishes" and field == "allergens":
        return [] if text == "" else [part.strip() for part in text.split(";")]
    if (dataset == "restaurants" and field == "is_open") or (
        dataset == "dishes" and field == "jain_friendly"
    ):
        lowered = text.casefold()
        if lowered in {"true", "1"}:
            return True
        if lowered in {"false", "0"}:
            return False
        return text
    numeric_fields = {
        "restaurants": {"lat", "lng", "rating", "price_band"},
        "dishes": {"spice_level", "price", "prep_minutes", "rating"},
    }
    if field in numeric_fields.get(dataset, set()):
        if text == "":
            return text
        try:
            number = float(text)
            return int(number) if number.is_integer() else number
        except (TypeError, ValueError):
            return text
    return value


def csv_field_inventory(
    dataset: str, headers: list[str], rows: list[dict[str, str]]
) -> dict[str, dict[str, Any]]:
    """Report CSV text storage and safe inferred value types per column."""
    result: dict[str, dict[str, Any]] = {}
    for field in sorted(headers):
        values = [row.get(field, "") for row in rows]
        normalized = [
            json_csv_value(dataset, field, value, from_csv=True) for value in values
        ]
        result[field] = {
            "storage_type": "string",
            "inferred_types": sorted({type_name(value) for value in normalized}),
            "empty_count": sum(not value.strip() for value in values),
            "distinct_nonempty_count": len(
                {
                    json.dumps(value, ensure_ascii=False, sort_keys=True)
                    for value, raw in zip(normalized, values, strict=True)
                    if raw.strip()
                }
            ),
        }
    return result


def compare_csv_json(
    dataset: str,
    json_records: list[Any],
    csv_records: list[dict[str, str]],
) -> dict[str, Any]:
    """Compare records by preserved IDs and report field-level differences."""
    id_key = "id"
    object_records = [record for record in json_records if isinstance(record, dict)]
    json_ids = [str(record[id_key]) for record in object_records if id_key in record]
    csv_ids = [str(record[id_key]) for record in csv_records if record.get(id_key)]
    duplicate_json_ids = sorted(
        identifier for identifier, count in Counter(json_ids).items() if count > 1
    )
    duplicate_csv_ids = sorted(
        identifier for identifier, count in Counter(csv_ids).items() if count > 1
    )
    json_by_id = {
        str(record[id_key]): record for record in object_records if id_key in record
    }
    csv_by_id = {
        str(record[id_key]): record for record in csv_records if record.get(id_key)
    }
    missing_from_csv = sorted(json_by_id.keys() - csv_by_id.keys())
    missing_from_json = sorted(csv_by_id.keys() - json_by_id.keys())
    mismatches: list[dict[str, str]] = []
    for identifier in sorted(json_by_id.keys() & csv_by_id.keys()):
        left = json_by_id[identifier]
        right = csv_by_id[identifier]
        for field in sorted(set(left) | set(right)):
            normalized_json = json_csv_value(
                dataset, field, left.get(field), from_csv=False
            )
            normalized_csv = json_csv_value(
                dataset, field, right.get(field), from_csv=True
            )
            if normalized_json != normalized_csv:
                mismatches.append({"id": identifier, "field": field})
    return {
        "json_count": len(json_records),
        "csv_count": len(csv_records),
        "missing_from_csv_ids": missing_from_csv,
        "missing_from_json_ids": missing_from_json,
        "duplicate_json_ids": duplicate_json_ids,
        "duplicate_csv_ids": duplicate_csv_ids,
        "invalid_json_record_count": len(json_records) - len(object_records),
        "json_records_without_id_count": sum(
            id_key not in record for record in object_records
        ),
        "csv_records_without_id_count": sum(not row.get(id_key) for row in csv_records),
        "mismatches": mismatches,
        "consistent": not (
            missing_from_csv
            or missing_from_json
            or duplicate_json_ids
            or duplicate_csv_ids
            or len(json_records) != len(object_records)
            or any(id_key not in record for record in object_records)
            or any(not row.get(id_key) for row in csv_records)
            or mismatches
        ),
    }


def validate_datasets(
    files: DatasetFiles,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Load and validate data, returning raw records plus compact report facts."""
    json_names = {
        "restaurants": "restaurants.json",
        "dishes": "dishes.json",
        "intents": "intents.json",
    }
    csv_names = {"restaurants": "restaurants.csv", "dishes": "dishes.csv"}
    records: dict[str, Any] = {}
    csv_data: dict[str, Any] = {}
    schema_reports: dict[str, Any] = {}
    issues: list[dict[str, Any]] = []
    for dataset, filename in json_names.items():
        try:
            payload = load_json(files.files[filename])
        except DatasetReadError as exc:
            records[dataset] = []
            schema_reports[dataset] = {
                "top_level_type": "unreadable",
                "record_count": None,
                "field_names": [],
                "field_inventory": {},
            }
            issues.append(
                {
                    "severity": "critical",
                    "code": "json_read_error",
                    "dataset": dataset,
                    "detail": str(exc),
                }
            )
            continue
        if not isinstance(payload, list):
            issues.append(
                {
                    "severity": "critical",
                    "code": "top_level_not_array",
                    "dataset": dataset,
                    "observed_type": type_name(payload),
                }
            )
            records[dataset] = []
            schema_reports[dataset] = {
                "top_level_type": type_name(payload),
                "record_count": None,
                "field_names": [],
                "field_inventory": {},
            }
            continue
        records[dataset] = payload
        schema_reports[dataset], found_issues = inspect_record_schema(dataset, payload)
        issues.extend(found_issues)
    for dataset, filename in csv_names.items():
        try:
            headers, rows = load_csv(files.files[filename])
        except DatasetReadError as exc:
            csv_data[dataset] = {"headers": [], "records": []}
            issues.append(
                {
                    "severity": "critical",
                    "code": "csv_read_error",
                    "dataset": dataset,
                    "detail": str(exc),
                }
            )
            continue
        csv_data[dataset] = {"headers": headers, "records": rows}
        schema_reports.setdefault(dataset, {})["csv_schema"] = {
            "top_level_type": "table",
            "record_count": len(rows),
            "field_names": sorted(headers),
            "field_inventory": csv_field_inventory(dataset, headers, rows),
        }
        missing = sorted(EXPECTED_FIELDS[dataset] - set(headers))
        unexpected = sorted(set(headers) - EXPECTED_FIELDS[dataset])
        for field in missing:
            issues.append(
                {
                    "severity": "critical",
                    "code": "csv_missing_required_field",
                    "dataset": dataset,
                    "field": field,
                }
            )
        for field in unexpected:
            issues.append(
                {
                    "severity": "warning",
                    "code": "csv_unexpected_field",
                    "dataset": dataset,
                    "field": field,
                }
            )
        for line, row in enumerate(rows, start=2):
            for field in EXPECTED_FIELDS[dataset] & set(headers):
                if not row[field].strip():
                    # An empty allergens cell is a documented CSV representation of [].
                    if dataset == "dishes" and field == "allergens":
                        continue
                    issues.append(
                        {
                            "severity": "critical",
                            "code": "csv_empty_required_value",
                            "dataset": dataset,
                            "row": line,
                            "field": field,
                        }
                    )
        csv_ids = [row.get("id", "") for row in rows if row.get("id", "")]
        seen_ids: set[str] = set()
        duplicate_csv_ids: set[str] = set()
        for identifier in csv_ids:
            if identifier in seen_ids:
                duplicate_csv_ids.add(identifier)
            seen_ids.add(identifier)
        for identifier in sorted(duplicate_csv_ids):
            issues.append(
                {
                    "severity": "critical",
                    "code": "duplicate_csv_identifier",
                    "dataset": dataset,
                    "record_id": identifier,
                }
            )
    for dataset in ("restaurants", "dishes"):
        if (
            dataset in records
            and dataset in csv_data
            and schema_reports[dataset].get("top_level_type") == "array"
        ):
            csv_records = csv_data[dataset]["records"]
            comparison = compare_csv_json(dataset, records[dataset], csv_records)
            schema_reports[dataset]["csv_json_consistency"] = comparison
            if not comparison["consistent"]:
                issues.append(
                    {
                        "severity": "critical",
                        "code": "csv_json_mismatch",
                        "dataset": dataset,
                        "mismatch_count": len(comparison["mismatches"]),
                        "missing_from_csv_count": len(
                            comparison["missing_from_csv_ids"]
                        ),
                        "missing_from_json_count": len(
                            comparison["missing_from_json_ids"]
                        ),
                    }
                )
    fingerprints: dict[str, Any] = {}
    for name in sorted(files.files):
        path = files.files[name]
        try:
            fingerprints[name] = {
                "path": str(path.relative_to(files.directory)),
                "sha256": sha256_file(path),
                "bytes": path.stat().st_size,
            }
        except OSError as exc:
            fingerprints[name] = {"path": str(path), "error": str(exc)}
            issues.append(
                {"severity": "critical", "code": "fingerprint_error", "file": name}
            )
    return records, csv_data, {"schemas": schema_reports, "files": fingerprints}, issues
