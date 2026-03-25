"""
Blocking rules: deterministic filters to prevent obvious non-matches.
Used after similarity enrichment; blocked pairs are excluded from candidates but counted in metrics.
"""
import re
from typing import Any


def extract_years(text: str) -> set[int]:
    """Return set of 4-digit years (20xx) found in text."""
    if not text or not isinstance(text, str):
        return set()
    return {int(m) for m in re.findall(r"\b(20\d{2})\b", text)}


# Simple entity heuristic: title-case or all-caps words (length >= 3), and known proper nouns
_ENTITY_PATTERN = re.compile(
    r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\b"  # Title Case phrases
    r"|\b([A-Z]{2,})\b"  # ALLCAPS
    r"|\b([A-Z][a-z]{2,})\b"  # Single Title word
)
# Drop common non-entities that look like title case
_ENTITY_STOP = frozenset({"will", "the", "yes", "no", "first", "before", "after", "which", "when", "what", "who", "how", "may", "might", "could", "would", "should", "must", "shall", "end", "date", "happen", "happens", "happened", "ipo", "by"})


def extract_entities(text: str) -> set[str]:
    """Simple heuristic: extract likely entities (title-case / ALLCAPS words). Returns lowercased set."""
    if not text or not isinstance(text, str):
        return set()
    seen: set[str] = set()
    for m in _ENTITY_PATTERN.finditer(text):
        for g in m.groups():
            if g:
                w = g.strip().lower()
                if len(w) >= 3 and w not in _ENTITY_STOP:
                    seen.add(w)
    # Also split on " vs " and " vs. " for "X vs Y" style
    for part in re.split(r"\s+vs\.?\s+", text, flags=re.IGNORECASE):
        for m in re.finditer(r"[A-Za-z][a-zA-Z]{2,}", part):
            w = m.group(0).lower()
            if w not in _ENTITY_STOP:
                seen.add(w)
    return seen


# Question type buckets (regex-based)
_QUESTION_TYPE_RULES = [
    (re.compile(r"\b(?:which|who)\s+(?:company|ipo|stock|will)\s+(?:go\s+)?(?:public|first)\b", re.I), "first_to"),
    (re.compile(r"\b(?:which|who)\s+.+\s+first\b", re.I), "first_to"),
    (re.compile(r"\b(?:which|who)\s+will\s+(?:win|first)\b", re.I), "winner"),
    (re.compile(r"\b(?:will|won\'t)\s+.+\s+(?:by|before)\s+(?:end\s+of\s+)?(?:20\d{2})\b", re.I), "by_date"),
    (re.compile(r"\b(?:will|won\'t)\s+.+\s+(?:in\s+)?20\d{2}\b", re.I), "by_date"),
    (re.compile(r"\bwill\s+.+\s+happen\b", re.I), "will_happen"),
    (re.compile(r"\b(?:will|won\'t)\s+.+\b", re.I), "will_happen"),
    (re.compile(r"\b(?:above|below|over|under)\s+[\d.]+\b", re.I), "numeric_threshold"),
    (re.compile(r"\b(?:exceed|reach|hit)\s+[\d.]+\b", re.I), "numeric_threshold"),
]


def classify_question_type(text: str) -> str:
    """Classify into a small finite set: winner, will_happen, by_date, first_to, numeric_threshold, other."""
    if not text or not isinstance(text, str):
        return "other"
    t = text.strip()
    for pattern, qtype in _QUESTION_TYPE_RULES:
        if pattern.search(t):
            return qtype
    return "other"


# Incompatible pairs: (type_a, type_b) -> block
_INCOMPATIBLE_TYPES = frozenset({
    ("first_to", "by_date"),
    ("by_date", "first_to"),
    ("winner", "by_date"),
    ("by_date", "winner"),
    ("winner", "numeric_threshold"),
    ("numeric_threshold", "winner"),
    ("first_to", "numeric_threshold"),
    ("numeric_threshold", "first_to"),
})


def should_block(
    poly_title: str,
    kalshi_title: str,
    poly_rules: list[Any] | None = None,
    kalshi_rules: list[Any] | None = None,
) -> tuple[bool, str | None]:
    """
    Returns (True, reason_str) if the pair should be blocked, else (False, None).
    Deterministic. Reasons: year_mismatch, entity_mismatch, question_type_mismatch.
    """
    poly_title = (poly_title or "").strip()
    kalshi_title = (kalshi_title or "").strip()

    # A) Year mismatch
    years_a = extract_years(poly_title)
    years_b = extract_years(kalshi_title)
    if years_a and years_b and years_a.isdisjoint(years_b):
        return (True, "year_mismatch")

    # B) Entity overlap
    entities_a = extract_entities(poly_title)
    if poly_rules:
        for r in poly_rules:
            if isinstance(r, str):
                entities_a |= extract_entities(r)
    entities_b = extract_entities(kalshi_title)
    if kalshi_rules:
        for r in kalshi_rules:
            if isinstance(r, str):
                entities_b |= extract_entities(r)
    if len(entities_a) >= 2 and len(entities_b) >= 2:
        inter = len(entities_a & entities_b)
        union = len(entities_a | entities_b)
        jaccard = inter / union if union else 0.0
        if jaccard < 0.2:
            return (True, "entity_mismatch")

    # C) Question type mismatch
    type_a = classify_question_type(poly_title)
    type_b = classify_question_type(kalshi_title)
    pair = (type_a, type_b)
    if pair in _INCOMPATIBLE_TYPES or (type_b, type_a) in _INCOMPATIBLE_TYPES:
        return (True, "question_type_mismatch")

    return (False, None)
