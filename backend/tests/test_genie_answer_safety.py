"""Regression checks for allergy wording, independent of external services."""

import unittest

from backend.app.agent.answer_safety import (
    ALLERGY_NOTE,
    NEUTRAL_ANSWER,
    protect_answer,
)


class TestAnswerSafety(unittest.TestCase):
    def test_common_unsupported_claims(self):
        for text in (
            "Urban Junction offers **Pani Puri** for ₹92, is peanut-free, "
            "and delivers in about 28 minutes.",
            "It is **peanut-free**.",
            "It contains no peanuts.",
            "It is free of gluten.",
            "It does not contain eggs.",
            "It is safe for customers with a peanut allergy.",
            "It is allergy-safe.",
            "It is dairy‑free.",
            "It is guaranteed safe.",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    protect_answer(text, "Avoid peanuts", excludes_allergens=True),
                    NEUTRAL_ANSWER + "\n\n" + ALLERGY_NOTE,
                )

    def test_qualified_catalog_wording_is_preserved(self):
        text = "No peanuts declared in the catalog. Declared: gluten."
        self.assertEqual(
            protect_answer(text, "Find a meal", excludes_allergens=True),
            text + "\n\n" + ALLERGY_NOTE,
        )

    def test_filter_and_request_context_add_note(self):
        text = "Please review the matching dishes."
        for request, excluded in (("Avoid peanuts", False), ("Show meals", True)):
            with self.subTest(request=request, excluded=excluded):
                self.assertEqual(
                    protect_answer(text, request, excludes_allergens=excluded),
                    text + "\n\n" + ALLERGY_NOTE,
                )

    def test_ordinary_answer_is_unchanged(self):
        text = "Review **Pani Puri** for ₹92."
        self.assertEqual(
            protect_answer(text, "Find a spicy meal", excludes_allergens=False),
            text,
        )

    def test_detects_explicit_claim_without_allergy_request(self):
        self.assertEqual(
            protect_answer("Peanut-free.", "Find food", excludes_allergens=False),
            NEUTRAL_ANSWER + "\n\n" + ALLERGY_NOTE,
        )

    def test_disclaimer_survives_truncation(self):
        answer = protect_answer("x" * 9000, "Exclude peanuts", excludes_allergens=False)
        self.assertEqual(len(answer), 8000)
        self.assertTrue(answer.endswith(ALLERGY_NOTE))
