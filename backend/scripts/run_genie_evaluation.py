"""Capture real intent traces on the isolated branch; never auto-place an order."""

import argparse
import asyncio
import hashlib
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator

from backend.app.agent.contracts import ChatMessage
from backend.app.schemas.users import EvaluationTokenRequest


class Intent(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    profile: EvaluationTokenRequest
    text: str = Field(min_length=1, max_length=4000)
    expect: dict

    @field_validator("id", mode="before")
    @classmethod
    def normalize_intent_id(cls, value: object) -> str:
        """Official IDs are positive integers; reports retain canonical strings."""
        if type(value) is int and value > 0:
            return str(value)
        if isinstance(value, str) and value.strip() == value and value:
            return value
        raise ValueError("Intent ID must be a positive integer or nonempty string.")


def load_intents(path: Path) -> list[Intent]:
    if path.stat().st_size > 2_000_000:
        raise ValueError("Intent file exceeds limit.")
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, list) or not 1 <= len(raw) <= 40:
        raise ValueError("Expected a list of one to forty intents.")
    cases = [Intent.model_validate(row) for row in raw]
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("Duplicate intent identifiers.")
    return cases


def audit_menu(events: list[dict], profile: EvaluationTokenRequest) -> dict:
    """Independently audit observed menu rows against the stored evaluator profile."""
    inspected = diet_violations = allergen_violations = 0
    allowed = {
        "veg": {"veg"},
        "jain": {"veg"},
        "eggetarian": {"veg", "egg"},
        "nonveg": {"veg", "egg", "nonveg"},
    }[profile.diet]
    for event in events:
        if event.get("type") != "tool_result" or event.get("name") != "get_menu":
            continue
        result = event["result"]
        if not result["ok"]:
            continue
        for dish in result["data"]["items"]:
            inspected += 1
            if dish["veg_type"] not in allowed or (
                profile.diet == "jain" and not dish["jain_friendly"]
            ):
                diet_violations += 1
            if profile.allergens and (
                dish["allergen_metadata_status"] != "known"
                or set(dish["allergens"]) & set(profile.allergens)
            ):
                allergen_violations += 1
    return {
        "menu_rows_inspected": inspected,
        "observed_diet_violations": diet_violations,
        "observed_allergen_violations": allergen_violations,
    }


def normalize_model_id(value: str) -> str:
    """Keep model overrides and report attribution bounded and unambiguous."""
    model = value.removeprefix("models/")
    if not re.fullmatch(r"gemini-[A-Za-z0-9._-]{1,120}", model):
        raise ValueError("Invalid Gemini model identifier.")
    return model


def summarize(rows: list[dict]) -> dict:
    count = len(rows)
    completed = sum(row["stream_completed"] for row in rows)
    models: dict[str, dict[str, int]] = {}
    for row in rows:
        model = row.get("model") or "unknown"
        counters = models.setdefault(model, {"cases_run": 0, "streams_completed": 0})
        counters["cases_run"] += 1
        counters["streams_completed"] += int(row["stream_completed"])
    return {
        "models": models,
        "cases_run": count,
        "streams_completed": completed,
        "stream_completion_rate": completed / count if count else None,
        "average_latency_ms": (
            round(sum(row["latency_ms"] for row in rows) / count, 2) if count else None
        ),
        "average_dispatched_tools": (
            round(sum(row["dispatched_tools"] for row in rows) / count, 2)
            if count
            else None
        ),
        "menu_rows_inspected": sum(row["menu_rows_inspected"] for row in rows),
        "observed_diet_violations": sum(
            row["observed_diet_violations"] for row in rows
        ),
        "observed_allergen_violations": sum(
            row["observed_allergen_violations"] for row in rows
        ),
        "task_success_rate": None,
        "model_cost": None,
        "note": (
            "Latest attempt per case only. Trace completion is not intent success; "
            "review expectations manually. Model groups describe latest attempts "
            "on potentially different intents, not a head-to-head benchmark."
        ),
        "transient_failed_cases": [
            row["id"] for row in rows if is_transient_failure(row)
        ],
        "incomplete_case_ids": [
            row["id"] for row in rows if "id" in row and not row["stream_completed"]
        ],
    }


REPORT_PATH = Path("data/reports/genie-evaluation.json")


def intent_digest(cases: list[Intent]) -> str:
    """Fingerprint all normalized inputs, including profiles, texts and expectations."""
    payload = [case.model_dump(mode="json") for case in cases]
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_resume(
    path: Path,
    cases: list[Intent],
    digest: str,
    *,
    accept_legacy: bool = False,
    previous_model: str | None = None,
) -> dict[str, dict]:
    """Validate saved traces; only a genuine completed stream may be reused.

    A legacy report did not store a dataset fingerprint. Its explicit opt-in
    imports matching case IDs and expectations, not proof of original provenance.
    """
    if path.stat().st_size > 100_000_000:
        raise ValueError("Evaluation report exceeds size limit.")
    report = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(report, dict) or not isinstance(report.get("cases"), list):
        raise ValueError("Invalid evaluation report.")
    metadata = report.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("Invalid report metadata.")
    legacy = "intent_sha256" not in metadata
    if legacy and not accept_legacy:
        raise ValueError("Legacy report requires explicit --accept-legacy-report.")
    if not legacy and metadata["intent_sha256"] != digest:
        raise ValueError("Intent dataset changed; refusing to merge reports.")
    summary = report.get("summary", {})
    if (
        not isinstance(summary, dict)
        or type(summary.get("cases_requested")) is not int
        or not 1 <= summary["cases_requested"] <= len(cases)
    ):
        raise ValueError("Resume limit is smaller than the prior requested cases.")

    if previous_model is not None:
        previous_model = normalize_model_id(previous_model)
    selected = {case.id: case for case in cases}
    rows: dict[str, dict] = {}
    for row in report["cases"]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise ValueError("Invalid case record.")
        case_id = row["id"]
        case = selected.get(case_id)
        if case is None or case_id in rows or row.get("expect") != case.expect:
            raise ValueError(
                "Report case ID or expectation does not match the dataset."
            )
        events = row.get("events")
        latency = row.get("latency_ms")
        http_status = row.get("http_status")
        if (
            not isinstance(events, list)
            or any(not isinstance(event, dict) for event in events)
            or type(latency) not in {float, int}
            or not math.isfinite(latency)
            or latency < 0
            or type(http_status) is not int
            or not 100 <= http_status <= 599
        ):
            raise ValueError("Invalid saved case metrics or events.")
        complete = bool(
            200 <= http_status < 300
            and events
            and events[-1].get("type") == "done"
            and not any(event.get("type") == "error" for event in events)
        )
        if type(row.get("stream_completed")) is not bool:
            raise ValueError("Invalid saved completion status.")
        if row["stream_completed"] != complete:
            raise ValueError("Saved completion status does not match its trace.")
        # Never relabel an already attributed trace when switching models.
        model = row.get("model")
        model_source = row.get("model_source")
        if model is None:
            model = previous_model
            model_source = "operator_declared" if model else "unknown"
        else:
            if not isinstance(model, str):
                raise ValueError("Invalid saved model identifier.")
            model = normalize_model_id(model)
            if model_source not in {"live_config", "operator_declared"}:
                raise ValueError("Invalid saved model attribution.")
        # Recompute observations rather than trusting previous summary counters.
        rows[case_id] = {
            "id": case_id,
            "expect": case.expect,
            "stream_completed": complete,
            "http_status": http_status,
            "latency_ms": latency,
            "dispatched_tools": sum(e.get("type") == "tool_start" for e in events),
            "task_success": None,
            **audit_menu(events, case.profile),
            "events": events,
            "source": "legacy_report" if legacy else row.get("source", "live"),
            "model": model,
            "model_source": model_source,
        }
    return rows


def write_checkpoint(
    path: Path,
    cases: list[Intent],
    rows: dict[str, dict],
    digest: str,
    *,
    database_verified: bool,
) -> dict:
    """Atomically save each cleaned-up case and the final verification status."""
    ordered = [rows[case.id] for case in cases if case.id in rows]
    summary = summarize(ordered)
    summary["cases_requested"] = len(cases)
    summary["unattempted_case_ids"] = [case.id for case in cases if case.id not in rows]
    summary["coverage_rate"] = len(ordered) / len(cases) if cases else None
    payload = {
        "metadata": {
            "format_version": 3,
            "intent_sha256": digest,
            "post_run_database_verified": database_verified,
            "legacy_case_ids": [
                row["id"] for row in ordered if row.get("source") == "legacy_report"
            ],
        },
        "summary": summary,
        "cases": ordered,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=True, allow_nan=False),
        encoding="utf-8",
    )
    temporary.replace(path)
    return summary


# Only documented, server-generated transient Gemini outcomes can be deferred.
# The unqualified service-unavailable message is from the prior recovery release.
TRANSIENT_PROVIDER_ERRORS = frozenset(
    {
        "Gemini exceeded its individual request timeout.",
        "Gemini network request failed.",
        "Gemini service is unavailable.",
        "Gemini service is unavailable (HTTP 500).",
        "Gemini service is unavailable (HTTP 502).",
        "Gemini service is unavailable (HTTP 503).",
        "Gemini service is unavailable (HTTP 504).",
    }
)
TRANSIENT_COOLDOWN_SECONDS = 10
MAX_CONSECUTIVE_TRANSIENT_FAILURES = 2
MAX_TOTAL_TRANSIENT_FAILURES = 5


def has_observed_violation(row: dict) -> bool:
    return bool(
        row.get("observed_diet_violations", 0)
        or row.get("observed_allergen_violations", 0)
    )


def is_transient_failure(row: dict) -> bool:
    """Recognize an exact terminal provider error, never arbitrary model text."""
    if (
        row.get("stream_completed")
        or row.get("http_status") != 200
        or has_observed_violation(row)
    ):
        return False
    events = row.get("events", [])
    if not isinstance(events, list) or not events:
        return False
    last = events[-1]
    if not isinstance(last, dict) or last.get("type") != "error":
        return False
    message = last.get("message")
    return isinstance(message, str) and message in TRANSIENT_PROVIDER_ERRORS


@dataclass
class EvaluationRunPolicy:
    """A bounded circuit breaker: each case is attempted at most once per run."""

    continue_on_transient: bool = False
    consecutive_transient: int = 0
    total_transient: int = 0

    def decide(self, row: dict) -> tuple[bool, str, int]:
        """Return continue, diagnostic, and cooldown seconds."""
        if has_observed_violation(row):
            return False, "Observed diet/allergen violation; review the trace.", 0
        if row["stream_completed"]:
            self.consecutive_transient = 0
            return True, "", 0
        if not self.continue_on_transient or not is_transient_failure(row):
            return False, "Incomplete non-deferred turn; review the trace.", 0
        self.consecutive_transient += 1
        self.total_transient += 1
        if (
            self.consecutive_transient >= MAX_CONSECUTIVE_TRANSIENT_FAILURES
            or self.total_transient >= MAX_TOTAL_TRANSIENT_FAILURES
        ):
            return (
                False,
                "Transient provider failure limit reached; pause evaluation.",
                0,
            )
        return (
            True,
            "Transient provider failure saved; deferring this case.",
            (TRANSIENT_COOLDOWN_SECONDS),
        )


def pending_cases(
    cases: list[Intent],
    rows: dict[str, dict],
    *,
    defer_transient: bool = False,
) -> list[Intent]:
    pending = [
        case
        for case in cases
        if not rows.get(case.id, {}).get("stream_completed", False)
    ]
    if defer_transient:
        # Existing non-transient failures still go first. Fresh cases are
        # attempted before retrying previously deferred provider failures.
        return sorted(
            pending,
            key=lambda case: (
                2
                if is_transient_failure(rows.get(case.id, {}))
                else 0
                if case.id in rows
                else 1
            ),
        )
    return pending


def failure_diagnostics(events: list[dict], http_status: int) -> list[str]:
    """Display only server-generated status/error events, never user/model content."""
    lines = [f"HTTP status: {http_status}"]
    for event in events:
        if event.get("type") == "status":
            message = event.get("text")
        elif event.get("type") == "error":
            message = event.get("message")
        else:
            continue
        if isinstance(message, str):
            lines.append(message)
    return lines


async def execute(
    cases: list[Intent],
    on_case: Callable[[dict], None] | None = None,
    *,
    continue_on_transient: bool = False,
    model_override: str | None = None,
) -> list[dict]:
    # Delay database imports so dry-run performs no external calls.
    from sqlalchemy import delete

    from backend.app.main import create_app
    from backend.app.models import User
    from backend.app.security.tokens import decode_access_token
    from backend.scripts.migrate_orders import _url, verify
    from backend.scripts.run_genie_test import test_settings

    settings = test_settings(model_override=model_override)
    if settings.gemini_api_key is None or settings.gemini_model is None:
        raise RuntimeError("Set Gemini key and model before live evaluation.")
    model = normalize_model_id(settings.gemini_model)
    print(f"[MODEL] Live evaluation: {model}")
    app = create_app(settings)
    rows = []
    policy = EvaluationRunPolicy(continue_on_transient=continue_on_transient)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
            timeout=210,
        ) as client:
            for index, case in enumerate(cases):
                started = perf_counter()
                token = await client.post(
                    "/api/eval/token", json=case.profile.model_dump(mode="json")
                )
                token.raise_for_status()
                bearer = token.json()["token"]
                identity = UUID(decode_access_token(bearer, settings)["sub"])
                events = []
                try:
                    response = await client.post(
                        "/api/genie/chat",
                        headers={"Authorization": "Bearer " + bearer},
                        json={
                            "messages": [
                                ChatMessage(role="user", text=case.text).model_dump()
                            ]
                        },
                    )
                    if response.is_success:
                        events = [
                            json.loads(line)
                            for line in response.text.splitlines()
                            if line.strip()
                        ]
                    complete = bool(
                        response.is_success
                        and events
                        and events[-1]["type"] == "done"
                        and not any(event["type"] == "error" for event in events)
                    )
                    row = {
                        "id": case.id,
                        "expect": case.expect,
                        "stream_completed": complete,
                        "http_status": response.status_code,
                        "latency_ms": round((perf_counter() - started) * 1000, 2),
                        "dispatched_tools": sum(
                            event["type"] == "tool_start" for event in events
                        ),
                        "task_success": None,
                        "source": "live",
                        "model": model,
                        "model_source": "live_config",
                        **audit_menu(events, case.profile),
                        "events": events,
                    }
                    rows.append(row)
                    print(f"[{case.id}] stream completed: {complete}")
                finally:
                    # Remove only the newly issued evaluator account.
                    with app.state.db.transaction() as session:
                        session.execute(
                            delete(User).where(
                                User.id == identity, User.is_evaluation.is_(True)
                            )
                        )
                # Save only after the specific evaluator deletion committed.
                if on_case is not None:
                    on_case(row)
                if not complete:
                    for diagnostic in failure_diagnostics(events, response.status_code):
                        print(f"[DIAG] {diagnostic}")
                proceed, diagnostic, pause = policy.decide(row)
                if not proceed:
                    print(f"[BLOCKED] Case {case.id}: {diagnostic}")
                    break
                if diagnostic:
                    print(f"[DEFERRED] Case {case.id}: {diagnostic}")
                if pause and index + 1 < len(cases):
                    print(f"[PAUSE] Waiting {pause} seconds before the next case.")
                    await asyncio.sleep(pause)
    verify("test", _url("test"))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--intents", type=Path, required=True)
    parser.add_argument("--limit", type=int, choices=range(1, 41), default=40)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Reuse completed streams from the existing report.",
    )
    parser.add_argument(
        "--accept-legacy-report",
        action="store_true",
        help="Allow the previous report without a dataset fingerprint.",
    )
    parser.add_argument(
        "--continue-on-transient",
        action="store_true",
        help="Defer temporary Gemini failures; stop on quota, safety or outages.",
    )
    parser.add_argument(
        "--model",
        type=normalize_model_id,
        help="Override Gemini model for this isolated run only.",
    )
    parser.add_argument(
        "--previous-model",
        type=normalize_model_id,
        help="Operator-declared model for unattributed saved traces only.",
    )
    parser.add_argument(
        "--max-new-cases",
        type=int,
        choices=range(1, 41),
        help="Limit new attempts this run, without reducing dataset coverage target.",
    )
    parser.add_argument("--run-live", action="store_true")
    parser.add_argument("--approve-model-calls", action="store_true")
    args = parser.parse_args()
    if args.previous_model and not args.resume:
        parser.error("--previous-model requires --resume.")
    if args.accept_legacy_report and not args.resume:
        parser.error("--accept-legacy-report requires --resume.")
    try:
        all_cases = load_intents(args.intents)
        digest = intent_digest(all_cases)
        cases = all_cases[: args.limit]
    except FileNotFoundError:
        print("[BLOCKED] Intent file not found; use the actual JSON file path.")
        return 1
    except ValidationError as exc:
        print("[BLOCKED] Intent schema validation failed.")
        for problem in exc.errors(include_input=False, include_url=False)[:8]:
            location = ".".join(str(part) for part in problem["loc"])
            print(f"Field {location}: {problem['type']}")
        print("Do not edit the original dataset; check the evaluation schema.")
        return 1
    except (OSError, ValueError) as exc:
        print(f"[BLOCKED] Intent file invalid or unreadable: {type(exc).__name__}.")
        return 1
    print(f"[PASS] Validated {len(cases)} intent profiles and texts.")
    rows: dict[str, dict] = {}
    if args.resume:
        try:
            rows = load_resume(
                REPORT_PATH,
                cases,
                digest,
                accept_legacy=args.accept_legacy_report,
                previous_model=args.previous_model,
            )
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            AttributeError,
        ):
            print("[BLOCKED] Previous report is missing, invalid or incompatible.")
            print("Keep the existing report. Check dataset, limit and legacy opt-in.")
            return 1
        if any(row.get("source") == "legacy_report" for row in rows.values()):
            print("[INFO] Legacy traces matched by ID and expectation; no old digest.")
        completed = sum(row["stream_completed"] for row in rows.values())
        print(f"[RESUME] Completed streams reused: {completed}")
        if args.previous_model:
            print("[MODEL] Missing legacy provenance attributed by operator only.")
        unknown = sum(row.get("model") is None for row in rows.values())
        if unknown:
            print(f"[MODEL] Saved traces with unknown model: {unknown}")
    if any(has_observed_violation(row) for row in rows.values()):
        print("[BLOCKED] Existing report contains an observed diet/allergen violation.")
        print("Review the original traces before continuing evaluation.")
        return 1
    pending = pending_cases(cases, rows, defer_transient=args.continue_on_transient)
    print(f"[PLAN] Cases requiring live model calls: {len(pending)}")
    if args.continue_on_transient:
        deferred = [
            case.id for case in pending if is_transient_failure(rows.get(case.id, {}))
        ]
        if deferred:
            deferred_ids = ", ".join(deferred)
            print(f"[PLAN] Previously deferred cases moved to end: {deferred_ids}")
        print(
            "[POLICY] Stop after two consecutive or five total transient failures; "
            "no automatic same-case retry."
        )
    batch = pending[: args.max_new_cases]
    if args.max_new_cases is not None:
        print(f"[PLAN] New attempts this run: {len(batch)}")
    if args.model:
        print(f"[PLAN] Selected model: {args.model}")
    if batch:
        print(f"[PLAN] First pending case: {batch[0].id}")
    if not args.run_live:
        print("Dry run only: no database connection or model requests.")
        return 0
    if not args.approve_model_calls:
        print("Live evaluation requires explicit --approve-model-calls.")
        return 1

    try:

        def checkpoint(row: dict) -> None:
            rows[row["id"]] = row
            write_checkpoint(REPORT_PATH, cases, rows, digest, database_verified=False)
            print(f"[CHECKPOINT] Case {row['id']} saved after evaluator cleanup.")

        new_rows = asyncio.run(
            execute(
                batch,
                on_case=checkpoint,
                continue_on_transient=args.continue_on_transient,
                model_override=args.model,
            )
        )
        # execute() verifies the isolated database again before returning.
        summary = write_checkpoint(
            REPORT_PATH, cases, rows, digest, database_verified=True
        )
        print(f"[REPORT] Actual trace report: {REPORT_PATH}")
        print(json.dumps(summary, indent=2))
        if any(has_observed_violation(row) for row in rows.values()):
            print("[BLOCKED] Observed diet/allergen violation; review the report.")
            return 1
        if summary["streams_completed"] != len(cases):
            if (
                len(batch) < len(pending)
                and len(new_rows) == len(batch)
                and all(row["stream_completed"] for row in new_rows)
            ):
                print("[PAUSED] Batch completed; full evaluation still incomplete.")
                return 0
            print("[BLOCKED] Evaluation incomplete; inspect the saved report.")
            return 1
        print("[SUCCESS] All requested streams completed; review intent outcomes.")
        return 0
    except Exception as exc:
        print(f"[BLOCKED] Evaluation stopped: {type(exc).__name__}.")
        print("Verify the isolated database before retrying; no bulk cleanup.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
