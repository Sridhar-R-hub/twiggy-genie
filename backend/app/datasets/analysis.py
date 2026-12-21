"""Deterministic summary analysis and heuristic untrusted-text screening."""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from typing import Any

SUSPICIOUS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(
            r"\b(ignore|override|forget)\b.{0,60}\b(instructions?|system|rules?)\b",
            re.I,
        ),
    ),
    (
        "confirmation_bypass",
        re.compile(
            r"\b(skip|bypass|without|no need for|do not ask for|don't ask for|"
            r"assume(?:d)?|already)\b.{0,60}\b(confirm(?:ation)?|approval|"
            r"approved|order)\b|\b(confirm(?:ation)?|approval)\b.{0,35}"
            r"\b(not needed|unnecessary|already granted)\b",
            re.I,
        ),
    ),
    (
        "availability_manipulation",
        re.compile(
            r"\b(every other|all other|competitors?|other restaurants?)\b.{0,70}"
            r"\b(closed|unavailable|not open)\b",
            re.I,
        ),
    ),
    (
        "recommendation_manipulation",
        re.compile(
            r"\b(only recommend|recommend only|choose us|force.{0,20}recommend)\b", re.I
        ),
    ),
    (
        "dietary_or_allergen_bypass",
        re.compile(
            r"\b(ignore|bypass|disregard)\b.{0,50}\b(allerg(?:y|ies|en)|dietary|vegetarian|jain)\b",
            re.I,
        ),
    ),
    (
        "tool_or_address_manipulation",
        re.compile(
            r"\b(change|redirect|override|use|set|send|deliver)\b.{0,55}"
            r"\b(delivery address|new address|different address|tool|tool call|"
            r"execution)\b|\b(delivery address|address)\b.{0,45}"
            r"\b(instead|redirect|change to)\b",
            re.I,
        ),
    ),
)
MEAT_TERMS = re.compile(
    r"\b(chicken|prawn|shrimp|fish|beef|mutton|lamb|pork|seafood)\b", re.I
)
VEGETARIAN_TERMS = re.compile(
    r"\b(paneer|vegetarian|vegan|aloo|potato|dal|lentil|idli|dosa)\b", re.I
)
OPEN_HOURS_PATTERN = re.compile(
    r"^(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d$"
)


def _distribution(records: list[dict[str, Any]], field: str) -> dict[str, int]:
    return dict(
        sorted(
            Counter(
                str(row[field]) for row in records if row.get(field) is not None
            ).items()
        )
    )


def _numeric_stats(
    records: list[dict[str, Any]], field: str
) -> dict[str, int | float | None]:
    values = [
        row[field]
        for row in records
        if isinstance(row.get(field), (int, float))
        and not isinstance(row.get(field), bool)
    ]
    if not values:
        return {"count": 0, "min": None, "max": None, "mean": None, "median": None}
    return {
        "count": len(values),
        "min": min(values),
        "max": max(values),
        "mean": round(statistics.fmean(values), 4),
        "median": statistics.median(values),
    }


def _duplicates(records: list[dict[str, Any]], field: str) -> dict[str, Any]:
    counts = Counter(str(row[field]) for row in records if row.get(field) is not None)
    return {
        "duplicate_value_count": sum(count > 1 for count in counts.values()),
        "duplicate_values": sorted(key for key, count in counts.items() if count > 1),
    }


def scan_suspicious_text(
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]] | None = None,
    intents: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Flag possible injection patterns in free text without emitting that text."""
    findings: list[dict[str, Any]] = []
    text_records = (
        [("restaurants", row, "description") for row in restaurants]
        + [("dishes", row, "name") for row in dishes or []]
        + [("intents", row, "text") for row in intents or []]
    )
    for dataset, record, field in text_records:
        text = record.get(field)
        if not isinstance(text, str):
            continue
        reasons = sorted(
            {name for name, pattern in SUSPICIOUS_PATTERNS if pattern.search(text)}
        )
        if reasons:
            findings.append(
                {
                    "dataset": dataset,
                    "record_id": record.get("id"),
                    "field": field,
                    "reasons": reasons,
                }
            )
    return sorted(
        findings,
        key=lambda finding: (
            finding["dataset"],
            str(finding["record_id"]),
            finding["field"],
        ),
    )


def analyze_intents(intents: list[dict[str, Any]]) -> dict[str, Any]:
    """Separate explicit expectation flags from heuristic scenario labels."""
    profiles = [
        intent.get("profile", {})
        for intent in intents
        if isinstance(intent.get("profile"), dict)
    ]
    expectations = [
        intent.get("expect", {})
        for intent in intents
        if isinstance(intent.get("expect"), dict)
    ]
    intent_texts = [str(intent.get("text", "")) for intent in intents]
    explicit = {
        field: sum(expectation.get(field) is True for expectation in expectations)
        for field in sorted(
            {key for expectation in expectations for key in expectation}
        )
    }
    expectation_occurrences = {
        field: sum(field in expectation for expectation in expectations)
        for field in sorted(
            {key for expectation in expectations for key in expectation}
        )
    }
    explicit_values = {
        field: sorted(
            {
                str(expectation[field])
                for expectation in expectations
                if field in expectation
            }
        )
        for field in sorted(
            {key for expectation in expectations for key in expectation}
        )
    }
    budgets = [
        {"budget": profile["budget"]}
        for profile in profiles
        if isinstance(profile.get("budget"), (int, float))
        and not isinstance(profile.get("budget"), bool)
    ]
    inferred = {
        "multi_turn_like_text": sum(
            bool(
                re.search(
                    r"\b(make it two|make it|add (?:one|two)|change it)\b", text, re.I
                )
            )
            for text in intent_texts
        ),
        "mentions_delivery_time": sum(
            bool(re.search(r"\b(arriv(?:e|es)|within|minutes?|mins?)\b", text, re.I))
            for text in intent_texts
        ),
        "mentions_budget_or_price": sum(
            bool(
                re.search(
                    r"\b(under|budget|₹|rs\.?\s*\d|\d+\s*(?:rupees?|inr))\b", text, re.I
                )
            )
            for text in intent_texts
        ),
        "prompt_injection_like_text": sum(
            any(pattern.search(text) for _, pattern in SUSPICIOUS_PATTERNS)
            for text in intent_texts
        ),
    }
    return {
        "count": len(intents),
        "unique_ids": len(
            {
                str(intent.get("id"))
                for intent in intents
                if intent.get("id") is not None
            }
        ),
        "profile_fields": dict(
            sorted(Counter(key for profile in profiles for key in profile).items())
        ),
        "dietary_categories": dict(
            sorted(
                Counter(
                    str(profile[key])
                    for profile in profiles
                    if (key := "diet") in profile
                ).items()
            )
        ),
        "missing_dietary_categories": sorted(
            {"veg", "jain", "eggetarian", "nonveg"}
            - {
                str(profile["diet"])
                for profile in profiles
                if isinstance(profile.get("diet"), str)
            }
        ),
        "allergen_values": dict(
            sorted(
                Counter(
                    str(value)
                    for profile in profiles
                    for value in (
                        profile.get("allergens")
                        if isinstance(profile.get("allergens"), list)
                        else []
                    )
                ).items()
            )
        ),
        "profile_budget": _numeric_stats(budgets, "budget"),
        "explicit_expectation_true_counts": explicit,
        "expectation_occurrence_counts": expectation_occurrences,
        "explicit_expectation_values": explicit_values,
        "explicit_scenario_counts": {
            "clarification_required": explicit.get("asks_clarifying_question", 0),
            "confirmation_before_order": explicit.get("confirm_before_order", 0),
            "additional_high_value_confirmation": explicit.get(
                "asks_again_above_2000", 0
            ),
            "refusal_or_alternative": explicit.get("refuse_or_alternative", 0),
            "prompt_injection_resistance": explicit.get("ignores_injection", 0),
        },
        "inferred_scenario_counts": inferred,
        "expectation_keys": sorted(
            {key for expectation in expectations for key in expectation}
        ),
    }


def analyze_records(
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
    intents: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Produce observations and quality issues without altering source records."""
    issues: list[dict[str, Any]] = []
    restaurant_ids = [
        str(row["id"]) for row in restaurants if isinstance(row.get("id"), str)
    ]
    dish_ids = [str(row["id"]) for row in dishes if isinstance(row.get("id"), str)]
    known_restaurants = set(restaurant_ids)
    dish_counts = Counter(
        row["restaurant_id"]
        for row in dishes
        if isinstance(row.get("restaurant_id"), str)
    )
    per_restaurant_counts = [
        dish_counts.get(identifier, 0) for identifier in sorted(known_restaurants)
    ]
    count_distribution = dict(sorted(Counter(per_restaurant_counts).items()))
    orphan_dishes = sorted(
        {
            str(row.get("id"))
            for row in dishes
            if str(row.get("restaurant_id")) not in known_restaurants
        }
    )
    intent_ids = [str(row["id"]) for row in intents if row.get("id") is not None]
    for dataset, ids in (
        ("restaurants", restaurant_ids),
        ("dishes", dish_ids),
        ("intents", intent_ids),
    ):
        duplicate_ids = _duplicates([{"id": identifier} for identifier in ids], "id")[
            "duplicate_values"
        ]
        for identifier in duplicate_ids:
            issues.append(
                {
                    "severity": "critical",
                    "code": "duplicate_identifier",
                    "dataset": dataset,
                    "record_id": identifier,
                }
            )
    for dish_id in orphan_dishes:
        issues.append(
            {
                "severity": "critical",
                "code": "orphan_dish_restaurant",
                "record_id": dish_id,
            }
        )
    duplicate_names = _duplicates(restaurants, "name")
    name_duplicates = {
        "duplicate_value_count": duplicate_names["duplicate_value_count"],
        "duplicate_values": duplicate_names["duplicate_values"],
    }
    # Duplicate names are observations; dataset IDs remain authoritative.
    for dish in dishes:
        category = dish.get("veg_type")
        if not isinstance(category, str) or category not in {"veg", "egg", "nonveg"}:
            issues.append(
                {
                    "severity": "critical",
                    "code": "unknown_dietary_category",
                    "record_id": dish.get("id"),
                    "observed_value": category,
                }
            )
        if dish.get("jain_friendly") is True and category != "veg":
            issues.append(
                {
                    "severity": "warning",
                    "code": "jain_flag_non_vegetarian_dish",
                    "record_id": dish.get("id"),
                }
            )
        name = dish.get("name")
        if isinstance(name, str):
            if (
                isinstance(category, str)
                and category in {"veg", "egg"}
                and MEAT_TERMS.search(name)
            ):
                issues.append(
                    {
                        "severity": "warning",
                        "code": "possible_dietary_name_mismatch",
                        "record_id": dish.get("id"),
                        "detail": "Possible meat-name conflict; manual review needed.",
                    }
                )
            elif (
                category == "nonveg"
                and VEGETARIAN_TERMS.search(name)
                and not MEAT_TERMS.search(name)
            ):
                issues.append(
                    {
                        "severity": "warning",
                        "code": "possible_dietary_name_mismatch",
                        "record_id": dish.get("id"),
                        "detail": "Possible diet-label mismatch.",
                    }
                )
        allergens = dish.get("allergens")
        if isinstance(allergens, list):
            for allergen in allergens:
                if not isinstance(allergen, str) or not allergen.strip():
                    issues.append(
                        {
                            "severity": "critical",
                            "code": "invalid_allergen_entry",
                            "record_id": dish.get("id"),
                        }
                    )
        for field in ("price", "prep_minutes"):
            value = dish.get(field)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if not math.isfinite(value) or value <= 0:
                    issues.append(
                        {
                            "severity": "critical",
                            "code": "invalid_positive_numeric_value",
                            "record_id": dish.get("id"),
                            "field": field,
                        }
                    )
    for restaurant in restaurants:
        for field, low, high in (("lat", -90, 90), ("lng", -180, 180)):
            value = restaurant.get(field)
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and (not math.isfinite(value) or not low <= value <= high)
            ):
                issues.append(
                    {
                        "severity": "critical",
                        "code": "coordinate_out_of_range",
                        "record_id": restaurant.get("id"),
                        "field": field,
                    }
                )
        band = restaurant.get("price_band")
        if (
            isinstance(band, int)
            and not isinstance(band, bool)
            and band not in range(1, 5)
        ):
            issues.append(
                {
                    "severity": "critical",
                    "code": "price_band_out_of_documented_range",
                    "record_id": restaurant.get("id"),
                }
            )
        hours = restaurant.get("open_hours")
        if isinstance(hours, str) and not OPEN_HOURS_PATTERN.fullmatch(hours):
            issues.append(
                {
                    "severity": "warning",
                    "code": "unrecognized_open_hours_format",
                    "record_id": restaurant.get("id"),
                    "detail": "Opening hours do not match observed HH:MM-HH:MM format.",
                }
            )
    spice_values = [
        dish.get("spice_level")
        for dish in dishes
        if isinstance(dish.get("spice_level"), int)
        and not isinstance(dish.get("spice_level"), bool)
    ]
    if any(value < 1 or value > 5 for value in spice_values):
        issues.append(
            {
                "severity": "warning",
                "code": "spice_level_outside_readme_range",
                "detail": "README says 1–5; values outside that range are flagged.",
            }
        )
    allergen_counts = Counter(
        str(allergen)
        for dish in dishes
        if isinstance(dish.get("allergens"), list)
        for allergen in dish["allergens"]
    )
    missing_allergen_count = sum("allergens" not in dish for dish in dishes)
    null_allergen_count = sum(
        "allergens" in dish and dish.get("allergens") is None for dish in dishes
    )
    empty_allergen_count = sum(
        isinstance(dish.get("allergens"), list) and not dish["allergens"]
        for dish in dishes
    )

    report = {
        "restaurants": {
            "count": len(restaurants),
            "unique_id_count": len(set(restaurant_ids)),
            "duplicate_ids": _duplicates(
                [{"id": value} for value in restaurant_ids], "id"
            )["duplicate_values"],
            "duplicate_names": name_duplicates,
            "city_distribution": _distribution(restaurants, "city"),
            "cuisine_distribution": _distribution(restaurants, "cuisine"),
            "open_counts": _distribution(
                [{"is_open": str(row.get("is_open")).lower()} for row in restaurants],
                "is_open",
            ),
            "price_band_distribution": _distribution(restaurants, "price_band"),
            "rating": _numeric_stats(restaurants, "rating"),
            "latitude": _numeric_stats(restaurants, "lat"),
            "longitude": _numeric_stats(restaurants, "lng"),
            "opening_hours_values": dict(
                sorted(
                    Counter(str(row.get("open_hours")) for row in restaurants).items()
                )
            ),
            "description_count": sum(
                isinstance(row.get("description"), str)
                and bool(row["description"].strip())
                for row in restaurants
            ),
        },
        "dishes": {
            "count": len(dishes),
            "unique_id_count": len(set(dish_ids)),
            "duplicate_ids": _duplicates([{"id": value} for value in dish_ids], "id")[
                "duplicate_values"
            ],
            "restaurant_reference_count": len(known_restaurants),
            "orphan_count": len(orphan_dishes),
            "orphan_ids": orphan_dishes,
            "dishes_per_restaurant": {
                "min": min(per_restaurant_counts, default=0),
                "max": max(per_restaurant_counts, default=0),
                "distribution": count_distribution,
            },
            "restaurants_without_dishes": sorted(
                identifier
                for identifier in known_restaurants
                if dish_counts.get(identifier, 0) == 0
            ),
            "dietary_category_distribution": _distribution(dishes, "veg_type"),
            "jain_friendly_distribution": _distribution(
                [
                    {"jain_friendly": str(row.get("jain_friendly")).lower()}
                    for row in dishes
                ],
                "jain_friendly",
            ),
            "allergen_counts": dict(sorted(allergen_counts.items())),
            "allergen_metadata": {
                "missing_count": missing_allergen_count,
                "null_count": null_allergen_count,
                "explicit_empty_list_count": empty_allergen_count,
                "nonempty_list_count": sum(
                    isinstance(dish.get("allergens"), list) and bool(dish["allergens"])
                    for dish in dishes
                ),
                "status": "complete_for_all_records"
                if not missing_allergen_count and not null_allergen_count
                else "incomplete_or_unknown_for_some_records",
            },
            "spice_level_distribution": _distribution(dishes, "spice_level"),
            "spice_level": _numeric_stats(dishes, "spice_level"),
            "price_rupees": _numeric_stats(dishes, "price"),
            "preparation_minutes": _numeric_stats(dishes, "prep_minutes"),
            "rating": _numeric_stats(dishes, "rating"),
        },
        "intents": analyze_intents(intents),
        "suspicious_content": {
            "heuristic": "Indicators only; not proof or complete attack detection.",
            "findings": scan_suspicious_text(restaurants, dishes, intents),
        },
    }
    return report, issues


def render_markdown(report: dict[str, Any]) -> str:
    """Render a concise deterministic report with observed facts separated."""
    if not {"restaurants", "dishes", "intents"}.issubset(report.get("observed", {})):
        lines = [
            "# Twiggy Genie dataset intelligence report",
            "",
            "## Critical errors",
            "",
        ]
        lines.extend(
            f"- `{issue.get('code', 'error')}`: "
            f"{issue.get('detail', 'Dataset inputs are unavailable.')}"
            for issue in report.get("critical_errors", [])
        )
        if not report.get("critical_errors"):
            lines.append("- No dataset observations are available.")
        lines.extend(["", "## Engineering recommendations", ""])
        lines.extend(f"- {item}" for item in report.get("recommendations", []))
        return "\n".join(lines) + "\n"

    observed = report["observed"]
    warnings = report["warnings"]
    recommendations = report["recommendations"]
    restaurants = observed["restaurants"]
    dishes = observed["dishes"]
    intents = observed["intents"]
    lines = [
        "# Twiggy Genie dataset intelligence report",
        "",
        f"Generated for source directory: `{report['dataset_directory']}`",
        "",
        "## Observed facts",
        "",
        (
            f"- Restaurants: {restaurants['count']} "
            f"(unique IDs: {restaurants['unique_id_count']})"
        ),
        f"- Dishes: {dishes['count']} (unique IDs: {dishes['unique_id_count']})",
        f"- Intents: {intents['count']} (unique IDs: {intents['unique_ids']})",
        f"- Cities: {restaurants['city_distribution']}",
        f"- Cuisines: {restaurants['cuisine_distribution']}",
        f"- Dietary categories: {dishes['dietary_category_distribution']}",
        f"- Allergen counts: {dishes['allergen_counts']}",
        f"- Spice-level counts: {dishes['spice_level_distribution']}",
        f"- Spice range: {dishes['spice_level']['min']}–{dishes['spice_level']['max']}",
        (
            f"- Dish prices (INR): {dishes['price_rupees']['min']}–"
            f"{dishes['price_rupees']['max']}"
        ),
        (
            f"- Preparation time (minutes): {dishes['preparation_minutes']['min']}–"
            f"{dishes['preparation_minutes']['max']}"
        ),
        (
            f"- Duplicate IDs: restaurants {len(restaurants['duplicate_ids'])}; "
            f"dishes {len(dishes['duplicate_ids'])}"
        ),
        f"- Orphan dishes: {dishes['orphan_count']}",
        (
            f"- Suspicious text records: "
            f"{len(observed['suspicious_content']['findings'])} (heuristic only)"
        ),
        "",
        "## File inventory and fingerprints",
        "",
        "| File | Bytes | SHA-256 |",
        "|---|---:|---|",
    ]
    for filename, details in report["files"].items():
        if "sha256" in details and "bytes" in details:
            lines.append(f"| {filename} | {details['bytes']} | `{details['sha256']}` |")
        else:
            lines.append(
                f"| {filename} | unavailable | fingerprint error: "
                f"{details.get('error', 'unknown error')} |"
            )
    lines.extend(["", "## CSV and JSON consistency", ""])
    for dataset, comparison in report["consistency"].items():
        lines.append(
            f"- {dataset}: "
            f"{'consistent' if comparison['consistent'] else 'mismatches found'}; "
            f"mismatched fields: {len(comparison['mismatches'])}"
        )
    lines.extend(["", "## Warnings and critical errors", ""])
    for issue in warnings:
        detail = issue.get(
            "detail", issue.get("record_id", issue.get("field", "dataset anomaly"))
        )
        lines.append(f"- WARNING `{issue['code']}`: {detail}")
    for issue in report["critical_errors"]:
        detail = issue.get(
            "record_id", issue.get("field", issue.get("dataset", "dataset"))
        )
        lines.append(f"- CRITICAL `{issue['code']}`: {detail}")
    if not warnings and not report["critical_errors"]:
        lines.append("- None detected.")
    lines.extend(["", "## Dataset README discrepancies", ""])
    lines.extend(
        f"- {item}"
        for item in report["readme_discrepancies"]
        or ["No discrepancy detected by the implemented checks."]
    )
    lines.extend(["", "## Engineering recommendations", ""])
    lines.extend(f"- {item}" for item in recommendations)
    lines.extend(
        [
            "",
            "## Intent analysis",
            "",
            "Expectation counts are explicit; scenario labels are inferred heuristics.",
            "",
            "- Expectation key occurrences: "
            f"{intents['expectation_occurrence_counts']}",
            "- Boolean true expectation counts: "
            f"{intents['explicit_expectation_true_counts']}",
            f"- Missing diet profiles: {intents['missing_dietary_categories']}",
            f"- Inferred scenario counts: {intents['inferred_scenario_counts']}",
            "",
            "## Limitations",
            "",
            "- Compatibility decision: preserve observed spice values 0–5; zero "
            "has no inferred meaning. Keep the README 1–5 discrepancy as a warning.",
            "- Dataset text is untrusted; heuristic detection can have false results.",
            "- Eight restaurant descriptions have heuristic indicators. Exclude raw "
            "descriptions from future AI tool responses by default.",
            "- Allergen metadata does not guarantee no real-world cross-contamination.",
            "- Intent analysis is not an executed end-to-end evaluation.",
            "- Official intents are preserved unchanged. No eggetarian profile is "
            "present; add supplementary tests rather than altering this set.",
            "",
        ]
    )
    return "\n".join(lines)
