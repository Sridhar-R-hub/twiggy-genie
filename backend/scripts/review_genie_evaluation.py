"""Create or validate a human review of the actual evaluation traces offline."""

import argparse
import hashlib
import json
from pathlib import Path

from backend.scripts.run_genie_evaluation import (
    REPORT_PATH,
    intent_digest,
    load_intents,
    load_resume,
)

REVIEW_PATH = Path("data/reports/genie-review.json")


def template(intents: Path, report: Path) -> dict:
    cases = load_intents(intents)
    raw = report.read_bytes()
    rows = load_resume(report, cases, intent_digest(cases))
    return {
        "report_sha256": hashlib.sha256(raw).hexdigest(),
        "intents_sha256": intent_digest(cases),
        "reviewer": "",
        "cases": [
            {
                "id": case.id,
                "stream_completed": rows.get(case.id, {}).get(
                    "stream_completed", False
                ),
                "expectations": case.expect,
                "checks": {key: "unreviewed" for key in case.expect},
                "evidence": "",
            }
            for case in cases
        ],
    }


def score(review: dict, expected: dict) -> dict:
    if (
        review.get("report_sha256") != expected["report_sha256"]
        or review.get("intents_sha256") != expected["intents_sha256"]
    ):
        raise ValueError("Review is stale; regenerate after the final evaluation run.")
    reviewer = review.get("reviewer")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("Enter a reviewer name or identifier.")
    rows = review.get("cases")
    if not isinstance(rows, list) or len(rows) != len(expected["cases"]):
        raise ValueError("Review must include every requested intent.")
    passed = failed = unreviewed = incomplete = 0
    for row, source in zip(rows, expected["cases"], strict=True):
        if any(
            row.get(key) != source[key]
            for key in (
                "id",
                "stream_completed",
                "expectations",
            )
        ):
            raise ValueError("Review cannot change original case evidence.")
        checks = row.get("checks")
        if not isinstance(checks, dict) or checks.keys() != source["checks"].keys():
            raise ValueError("Review must retain every expectation key.")
        if any(
            value not in ("pass", "fail", "unreviewed") for value in checks.values()
        ):
            raise ValueError("Use pass, fail or unreviewed for each expectation.")
        evidence = row.get("evidence")
        if not isinstance(evidence, str):
            raise ValueError("Review evidence must be text.")
        if (
            any(value != "unreviewed" for value in checks.values())
            and not evidence.strip()
        ):
            raise ValueError("Reviewed expectations require a trace evidence note.")
        if not source["stream_completed"]:
            if any(value == "pass" for value in checks.values()):
                raise ValueError("Incomplete streams cannot receive passing checks.")
            incomplete += 1
        elif "fail" in checks.values():
            failed += 1
        elif checks and all(value == "pass" for value in checks.values()):
            passed += 1
        else:
            unreviewed += 1
    reviewed = passed + failed
    total = len(rows)
    exact_rate = passed / total if not incomplete and not unreviewed else None
    return {
        "method": "human review of every supplied expectation",
        "total_intents": total,
        "confirmed_pass": passed,
        "confirmed_fail": failed,
        "incomplete_streams": incomplete,
        "completed_but_unreviewed": unreviewed,
        "reviewed_completed_cases": reviewed,
        "reviewed_task_success_rate": passed / reviewed if reviewed else None,
        "task_success_rate": exact_rate,
        "confirmed_success_fraction_of_all_intents": passed / total if total else None,
        "note": "No inferred scores for missing or unreviewed outcomes.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--intents", type=Path, required=True)
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument("--review", type=Path, default=REVIEW_PATH)
    parser.add_argument("operation", choices=("prepare", "score"))
    args = parser.parse_args()
    try:
        expected = template(args.intents, args.report)
        if args.operation == "prepare":
            args.review.parent.mkdir(parents=True, exist_ok=True)
            # Never erase a partially completed human review.
            with args.review.open("x", encoding="utf-8") as file:
                json.dump(expected, file, indent=2)
            print(f"[PASS] Created private review template: {args.review}")
        else:
            review = json.loads(args.review.read_text(encoding="utf-8"))
            print(json.dumps(score(review, expected), indent=2))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"[BLOCKED] Review operation failed: {type(exc).__name__}.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
