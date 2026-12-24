"""Independent task-review metrics cannot treat stream completion as success."""

import copy
import unittest

from backend.scripts.review_genie_evaluation import score


class TestReview(unittest.TestCase):
    def test_partial_review_never_claims_full_success(self):
        first = {
            "id": "1",
            "stream_completed": True,
            "expectations": {"diet_ok": True, "confirm_before_order": True},
            "checks": {"diet_ok": "unreviewed", "confirm_before_order": "unreviewed"},
            "evidence": "",
        }
        second = first | {"id": "2", "stream_completed": False}
        expected = {
            "report_sha256": "report",
            "intents_sha256": "intents",
            "reviewer": "",
            "cases": [first, second],
        }
        review = copy.deepcopy(expected)
        review["reviewer"] = "Reviewer"
        pending = score(review, expected)
        self.assertIsNone(pending["task_success_rate"])
        self.assertEqual(pending["confirmed_pass"], 0)
        review["cases"][0]["checks"] = {
            "diet_ok": "pass",
            "confirm_before_order": "pass",
        }
        review["cases"][0]["evidence"] = "Inspected tool results and final message."
        result = score(review, expected)
        self.assertEqual(result["confirmed_pass"], 1)
        self.assertEqual(result["reviewed_task_success_rate"], 1)
        self.assertIsNone(result["task_success_rate"])
        self.assertEqual(result["confirmed_success_fraction_of_all_intents"], 0.5)
        review["cases"][1]["checks"] = {
            "diet_ok": "pass",
            "confirm_before_order": "pass",
        }
        review["cases"][1]["evidence"] = "Not valid: stream incomplete."
        with self.assertRaisesRegex(ValueError, "Incomplete streams"):
            score(review, expected)

    def test_report_digest_changes_block_review(self):
        expected = {"report_sha256": "new", "intents_sha256": "same", "cases": []}
        review = expected | {"report_sha256": "old"}
        with self.assertRaisesRegex(ValueError, "stale"):
            score(review, expected)
