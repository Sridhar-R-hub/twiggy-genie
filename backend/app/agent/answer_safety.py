"""Conservative presentation guard; commerce eligibility remains authoritative."""

import re

ALLERGY_NOTE = (
    "Catalog allergen information cannot verify ingredient absence or cross-contact. "
    "If you have an allergy, confirm ingredients and preparation with the restaurant."
)
NEUTRAL_ANSWER = (
    "I can report only the allergens declared in the catalog. "
    "Review any matching meal cards and their declared-allergen information."
)

_ALLERGEN = (
    r"(?:allergens?|peanuts?|groundnuts?|tree[ -]?nuts?|nuts?|dairy|milk|"
    r"gluten|wheat|soy(?:a|beans?)?|eggs?|shellfish)"
)
_ALLERGY_CONTEXT = re.compile(
    rf"\b(?:{_ALLERGEN}|allerg(?:y|ies|ic)|cross[ -]?(?:contact|contamination))\b",
    re.IGNORECASE,
)
# These intentionally catch even some benign quotations or negations. Replacing
# ambiguous claims is preferable to presenting an unsupported allergy guarantee.
_ABSENCE_CLAIM = re.compile(
    rf"\b{_ALLERGEN}[ -]*free\b"
    rf"|\bfree\s+(?:of|from)\s+(?:any\s+)?{_ALLERGEN}\b"
    rf"|\b(?:contains?\s+no|no|without|zero)\s+{_ALLERGEN}\b"
    r"(?!\s+(?:is\s+|are\s+|was\s+|were\s+)?(?:declared|listed|recorded|reported))"
    rf"|\b(?:does not|doesn't|do not|don't|never)\s+contain\s+"
    rf"(?:any\s+)?{_ALLERGEN}\b"
    rf"|\b{_ALLERGEN}\s+(?:is|are)\s+absent\b"
    r"|\ballerg(?:y|en)[ -]safe\b",
    re.IGNORECASE,
)
_SAFETY_CLAIM = re.compile(
    r"\b(?:safe\s+(?:for|to eat|to consume|with)|"
    r"(?:completely|perfectly|100\s*%)\s*safe|guaranteed|zero\s+risk)\b",
    re.IGNORECASE,
)


def _normalized(text: str) -> str:
    # Normalize common Markdown and Unicode spellings for detection only.
    return re.sub(r"[*_`]", " ", text).translate(
        str.maketrans({"–": "-", "—": "-", "‑": "-", "’": "'"})
    )


def protect_answer(text: str, request: str, *, excludes_allergens: bool) -> str:
    """Keep safe text, replace common unsupported claims, and qualify allergy turns.

    This is a wording backstop, not a medical assurance or exhaustive semantic
    classifier. It does not alter structured results, tools, or eligibility.
    """
    normalized = _normalized(text)
    allergy_context = (
        excludes_allergens
        or bool(_ALLERGY_CONTEXT.search(_normalized(request)))
        or bool(_ALLERGY_CONTEXT.search(normalized))
    )
    if _ABSENCE_CLAIM.search(normalized) or (
        allergy_context and _SAFETY_CLAIM.search(normalized)
    ):
        text = NEUTRAL_ANSWER
        allergy_context = True
    if allergy_context:
        # Reserve space rather than truncating the disclaimer.
        return text[: 8000 - len(ALLERGY_NOTE) - 2].rstrip() + "\n\n" + ALLERGY_NOTE
    return text[:8000]
