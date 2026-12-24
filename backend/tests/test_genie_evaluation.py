"""Evaluate report metrics without contacting database or model providers."""

import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pydantic import ValidationError

from backend.scripts.run_genie_evaluation import (
    EvaluationRunPolicy,
    Intent,
    audit_menu,
    failure_diagnostics,
    intent_digest,
    is_transient_failure,
    load_intents,
    load_resume,
    main,
    normalize_model_id,
    pending_cases,
    summarize,
    write_checkpoint,
)


class TestEvaluation(TestCase):
    def test_intent_validation_and_real_observation_metrics(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "intents.json"
            path.write_text(
                json.dumps(
                    [
                        {
                            "id": "fixture",
                            "profile": {
                                "diet": "veg",
                                "allergens": ["peanut"],
                                "city": "Delhi",
                            },
                            "text": "Find a vegetarian meal",
                            "expect": {"diet": True},
                        }
                    ]
                ),
                encoding="utf-8",
            )
            case = load_intents(path)[0]
        counts = audit_menu(
            [
                {
                    "type": "tool_result",
                    "name": "get_menu",
                    "result": {
                        "ok": True,
                        "data": {
                            "items": [
                                {
                                    "veg_type": "nonveg",
                                    "jain_friendly": False,
                                    "allergens": [],
                                    "allergen_metadata_status": "unknown",
                                }
                            ]
                        },
                    },
                }
            ],
            case.profile,
        )
        self.assertEqual(counts["observed_diet_violations"], 1)
        self.assertEqual(counts["observed_allergen_violations"], 1)
        metrics = summarize(
            [
                {
                    "stream_completed": True,
                    "latency_ms": 30,
                    "dispatched_tools": 1,
                    **counts,
                }
            ]
        )
        self.assertEqual(metrics["streams_completed"], 1)
        self.assertEqual(metrics["menu_rows_inspected"], 1)
        self.assertIsNone(metrics["task_success_rate"])
        self.assertIsNone(metrics["model_cost"])

    @staticmethod
    def fixture(intent_id: object) -> dict:
        return {
            "id": intent_id,
            "profile": {"diet": "veg", "allergens": [], "city": "Bengaluru"},
            "text": "Find a vegetarian meal",
            "expect": {"diet_ok": True},
        }

    def test_official_integer_ids_are_canonicalized_without_editing_file(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "intents.json"
            official_shape = [self.fixture(i) for i in range(1, 41)]
            source = json.dumps(official_shape).encode("utf-8")
            path.write_bytes(source)

            cases = load_intents(path)

            self.assertEqual(len(cases), 40)
            self.assertEqual(
                [case.id for case in cases], [str(i) for i in range(1, 41)]
            )
            self.assertEqual(path.read_bytes(), source)
            self.assertEqual(cases[0].expect, {"diet_ok": True})

    def test_mixed_canonical_duplicate_ids_rejected(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "intents.json"
            path.write_text(
                json.dumps([self.fixture(1), self.fixture("1")]),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Duplicate intent identifiers"):
                load_intents(path)

    def test_invalid_id_types_rejected(self):
        for invalid in (True, False, 0, -1, 1.5, None, "", " 1 "):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValidationError):
                    Intent.model_validate(self.fixture(invalid))

    def test_string_identifiers_remain_compatible(self):
        case = Intent.model_validate(self.fixture("scenario-001"))
        self.assertEqual(case.id, "scenario-001")

    def test_failure_diagnostics_omit_model_and_tool_payloads(self):
        events = [
            {"type": "status", "text": "Genie model step 2."},
            {"type": "message", "text": "private model response"},
            {"type": "tool_result", "result": {"data": "private result"}},
            {"type": "error", "message": "Gemini reached its output token limit."},
        ]
        self.assertEqual(
            failure_diagnostics(events, 200),
            [
                "HTTP status: 200",
                "Genie model step 2.",
                "Gemini reached its output token limit.",
            ],
        )

    @staticmethod
    def saved_row(case, *, complete=True):
        return {
            "id": case.id,
            "expect": case.expect,
            "stream_completed": complete,
            "http_status": 200,
            "latency_ms": 100.0,
            "dispatched_tools": 999,  # Deliberately wrong; must be recomputed.
            "menu_rows_inspected": 999,
            "task_success": None,
            "events": (
                [{"type": "message", "text": "Review your meal."}, {"type": "done"}]
                if complete
                else [{"type": "error", "message": "Gemini timeout."}]
            ),
        }

    def test_legacy_resume_skips_completed_and_retries_incomplete(self):
        cases = [Intent.model_validate(self.fixture(i)) for i in range(1, 4)]
        digest = intent_digest(cases)
        with TemporaryDirectory() as folder:
            report = Path(folder) / "report.json"
            report.write_text(
                json.dumps(
                    {
                        "summary": {"cases_requested": 3},
                        "cases": [
                            self.saved_row(cases[0]),
                            self.saved_row(cases[1], complete=False),
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "accept-legacy-report"):
                load_resume(report, cases, digest)
            rows = load_resume(report, cases, digest, accept_legacy=True)
            self.assertEqual(rows["1"]["source"], "legacy_report")
            self.assertEqual(rows["1"]["dispatched_tools"], 0)
            self.assertEqual(rows["1"]["menu_rows_inspected"], 0)
            self.assertEqual(
                [case.id for case in pending_cases(cases, rows)], ["2", "3"]
            )

            rows["2"] = self.saved_row(cases[1]) | {
                "source": "live",
                "dispatched_tools": 0,
                "menu_rows_inspected": 0,
                "observed_diet_violations": 0,
                "observed_allergen_violations": 0,
            }
            checkpoint = write_checkpoint(
                report, cases, rows, digest, database_verified=False
            )
            self.assertEqual(checkpoint["streams_completed"], 2)
            self.assertFalse(report.with_suffix(".json.tmp").exists())
            checkpoint_data = json.loads(report.read_text(encoding="utf-8"))
            self.assertFalse(checkpoint_data["metadata"]["post_run_database_verified"])
            resumed = load_resume(report, cases, digest)
            self.assertEqual([case.id for case in pending_cases(cases, resumed)], ["3"])
            self.assertEqual(resumed["1"]["source"], "legacy_report")

            final = write_checkpoint(
                report, cases, resumed, digest, database_verified=True
            )
            self.assertEqual(final["cases_requested"], 3)
            self.assertIsNone(final["task_success_rate"])
            self.assertTrue(
                json.loads(report.read_text(encoding="utf-8"))["metadata"][
                    "post_run_database_verified"
                ]
            )

    def test_resume_rejects_changed_dataset_duplicate_and_forged_completion(self):
        cases = [Intent.model_validate(self.fixture(i)) for i in range(1, 3)]
        digest = intent_digest(cases)
        changed = cases[0].model_copy(update={"text": "A changed prompt"})
        self.assertNotEqual(digest, intent_digest([changed, cases[1]]))
        row = self.saved_row(cases[0])
        with TemporaryDirectory() as folder:
            report = Path(folder) / "report.json"
            for metadata, rows in (
                ({"intent_sha256": "different"}, [row]),
                ({"intent_sha256": digest}, [row, row]),
                ({"intent_sha256": digest}, [row | {"events": [{"type": "error"}]}]),
                ({"intent_sha256": digest}, [row | {"expect": {"different": True}}]),
            ):
                with self.subTest(metadata=metadata, rows=rows):
                    report.write_text(
                        json.dumps(
                            {
                                "metadata": metadata,
                                "summary": {"cases_requested": 2},
                                "cases": rows,
                            }
                        ),
                        encoding="utf-8",
                    )
                    with self.assertRaises(ValueError):
                        load_resume(report, cases, digest)

    @staticmethod
    def failed(message):
        return {
            "id": "7",
            "http_status": 200,
            "stream_completed": False,
            "events": [{"type": "error", "message": message}],
        }

    def test_defer_known_provider_failures_but_not_other_errors(self):
        for message in (
            "Gemini exceeded its individual request timeout.",
            "Gemini network request failed.",
            "Gemini service is unavailable (HTTP 503).",
            "Gemini service is unavailable.",
        ):
            with self.subTest(message=message):
                self.assertTrue(is_transient_failure(self.failed(message)))

        for message in (
            "Gemini rate or quota limit reached. Try again later.",
            "Gemini rejected the API credentials.",
            "Gemini rejected the request or tool schema (HTTP 400).",
            "Genie exceeded the overall turn time limit.",
            "Gemini generated a malformed function call.",
            "Gemini blocked the response for safety reasons.",
        ):
            with self.subTest(message=message):
                self.assertFalse(is_transient_failure(self.failed(message)))

        self.assertFalse(
            is_transient_failure(
                {
                    "http_status": 200,
                    "stream_completed": False,
                    "events": [
                        {
                            "type": "message",
                            "text": "Gemini service is unavailable (HTTP 503).",
                        }
                    ],
                }
            )
        )

    def test_prior_transient_case_moves_behind_fresh_cases(self):
        cases = [Intent.model_validate(self.fixture(i)) for i in range(1, 10)]
        rows = {
            **{case.id: self.saved_row(case) for case in cases[:6]},
            "7": self.failed("Gemini exceeded its individual request timeout."),
        }
        self.assertEqual(
            [case.id for case in pending_cases(cases, rows)], ["7", "8", "9"]
        )
        self.assertEqual(
            [case.id for case in pending_cases(cases, rows, defer_transient=True)],
            ["8", "9", "7"],
        )
        rows["7"] = self.failed("Gemini rejected the API credentials.")
        self.assertEqual(
            [case.id for case in pending_cases(cases, rows, defer_transient=True)],
            ["7", "8", "9"],
        )

    def test_opt_in_circuit_breaker_stops_two_consecutive_failures(self):
        failed = self.failed("Gemini service is unavailable (HTTP 503).")
        self.assertFalse(EvaluationRunPolicy().decide(failed)[0])
        policy = EvaluationRunPolicy(continue_on_transient=True)
        proceed, message, pause = policy.decide(failed)
        self.assertTrue(proceed)
        self.assertIn("deferring", message)
        self.assertEqual(pause, 10)
        self.assertFalse(policy.decide(failed)[0])

    def test_success_resets_consecutive_but_not_total_failures(self):
        failed = self.failed("Gemini service is unavailable (HTTP 503).")
        policy = EvaluationRunPolicy(continue_on_transient=True)
        for _ in range(4):
            self.assertTrue(policy.decide(failed)[0])
            self.assertTrue(policy.decide({"stream_completed": True})[0])
        self.assertEqual(policy.consecutive_transient, 0)
        self.assertEqual(policy.total_transient, 4)
        self.assertFalse(policy.decide(failed)[0])

    def test_policy_stops_unsafe_observations_and_quota_immediately(self):
        policy = EvaluationRunPolicy(continue_on_transient=True)
        for message in (
            "Gemini rate or quota limit reached. Try again later.",
            "Gemini rejected the API credentials.",
        ):
            self.assertFalse(policy.decide(self.failed(message))[0])
        self.assertFalse(
            policy.decide(
                {
                    "stream_completed": True,
                    "observed_diet_violations": 1,
                }
            )[0]
        )
        failed_with_violation = self.failed(
            "Gemini service is unavailable (HTTP 503)."
        ) | {"observed_allergen_violations": 1}
        self.assertFalse(is_transient_failure(failed_with_violation))
        self.assertFalse(policy.decide(failed_with_violation)[0])

    def test_model_identifiers_are_validated(self):
        self.assertEqual(
            normalize_model_id("models/gemini-3.5-flash-lite"),
            "gemini-3.5-flash-lite",
        )
        for value in ("", "other-model", "gemini-foo/bar", "gemini-foo?key=x"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_model_id(value)

    def test_saved_model_provenance_is_preserved(self):
        cases = [Intent.model_validate(self.fixture(i)) for i in range(1, 3)]
        digest = intent_digest(cases)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            path.write_text(
                json.dumps(
                    {
                        "metadata": {"intent_sha256": digest},
                        "summary": {"cases_requested": 2},
                        "cases": [
                            self.saved_row(cases[0]),
                            self.saved_row(cases[1])
                            | {
                                "model": "gemini-3.5-flash-lite",
                                "model_source": "live_config",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            self.assertIsNone(load_resume(path, cases, digest)["1"]["model"])
            rows = load_resume(
                path, cases, digest, previous_model="gemini-3.1-flash-lite"
            )
            self.assertEqual(rows["1"]["model"], "gemini-3.1-flash-lite")
            self.assertEqual(rows["1"]["model_source"], "operator_declared")
            self.assertEqual(rows["2"]["model_source"], "live_config")
            metrics = write_checkpoint(
                path, cases, rows, digest, database_verified=True
            )
            self.assertEqual(
                metrics["models"],
                {
                    "gemini-3.1-flash-lite": {"cases_run": 1, "streams_completed": 1},
                    "gemini-3.5-flash-lite": {"cases_run": 1, "streams_completed": 1},
                },
            )
            resumed = load_resume(path, cases, digest, previous_model="gemini-other")
            self.assertEqual(resumed["1"]["model"], "gemini-3.1-flash-lite")
            self.assertEqual(resumed["2"]["model"], "gemini-3.5-flash-lite")

    def test_smoke_batch_preserves_completed_and_deferred_cases(self):
        with TemporaryDirectory() as folder:
            intents = Path(folder) / "intents.json"
            report = Path(folder) / "report.json"
            intents.write_text(
                json.dumps([self.fixture(i) for i in range(1, 41)]),
                encoding="utf-8",
            )
            cases = load_intents(intents)
            digest = intent_digest(cases)
            old_rows = [self.saved_row(case) for case in cases[:6]]
            for case in cases[6:9]:
                old_rows.append(
                    self.saved_row(case, complete=False)
                    | {
                        "events": [
                            {
                                "type": "error",
                                "message": "Gemini service is unavailable (HTTP 503).",
                            }
                        ],
                    }
                )
            report.write_text(
                json.dumps(
                    {
                        "metadata": {"intent_sha256": digest},
                        "summary": {"cases_requested": 40},
                        "cases": old_rows,
                    }
                ),
                encoding="utf-8",
            )

            async def fake_execute(batch, on_case, **options):
                self.assertEqual([case.id for case in batch], ["10"])
                self.assertEqual(options["model_override"], "gemini-3.5-flash-lite")
                row = self.saved_row(batch[0]) | {
                    "source": "live",
                    "model": options["model_override"],
                    "model_source": "live_config",
                    "dispatched_tools": 0,
                    "menu_rows_inspected": 0,
                    "observed_diet_violations": 0,
                    "observed_allergen_violations": 0,
                }
                on_case(row)
                return [row]

            args = [
                "evaluate",
                "--intents",
                str(intents),
                "--limit",
                "40",
                "--resume",
                "--continue-on-transient",
                "--model",
                "gemini-3.5-flash-lite",
                "--previous-model",
                "gemini-3.1-flash-lite",
                "--max-new-cases",
                "1",
                "--run-live",
                "--approve-model-calls",
            ]
            output = StringIO()
            with (
                patch("sys.argv", args),
                patch("backend.scripts.run_genie_evaluation.REPORT_PATH", report),
                patch("backend.scripts.run_genie_evaluation.execute", fake_execute),
                redirect_stdout(output),
            ):
                self.assertEqual(main(), 0)
            self.assertIn("[PAUSED] Batch completed", output.getvalue())
            saved = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(saved["summary"]["cases_requested"], 40)
            self.assertEqual(saved["summary"]["streams_completed"], 7)
            self.assertEqual(saved["summary"]["incomplete_case_ids"], ["7", "8", "9"])
            self.assertEqual(saved["summary"]["unattempted_case_ids"][0], "11")
            self.assertTrue(saved["metadata"]["post_run_database_verified"])
