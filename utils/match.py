import re
from difflib import SequenceMatcher
from typing import Any, List, Tuple

STOP_WORDS = {"will", "the", "a", "an", "yes", "no"}


def _token_set(text: str) -> set:
    """Lowercase word tokens (length >= 2) for overlap scoring."""
    if not text or not isinstance(text, str):
        return set()
    return {w.lower() for w in re.findall(r"[a-zA-Z]+", text) if len(w) >= 2 and w.lower() not in STOP_WORDS}


def lexical_score(a: str, b: str) -> float:
    """
    Cheap lexical similarity 0–1: token set overlap (Jaccard-like).
    Used for recall stage only; not used for final similarity.
    """
    ta, tb = _token_set(a), _token_set(b)
    if not ta and not tb:
        return 1.0
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    union = len(ta | tb)
    return inter / union if union else 0.0


def normalize_text(text: str) -> str:
    """Lowercase, remove punctuation and common/junk words, collapse whitespace."""
    if not text or not isinstance(text, str):
        return ""
    s = text.lower().strip()
    s = re.sub(r"[^\w\s]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    words = s.split()
    words = [w for w in words if w not in STOP_WORDS]
    return " ".join(words)

def similarity(a: str, b: str) -> float:
    """Return similarity ratio between 0 and 1 using SequenceMatcher."""
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()

def poly_text(m: Any) -> str:
    """Best available Polymarket question/title."""
    return (m.get("question") or m.get("title") or "").strip() or ""

def kalshi_text(m: Any) -> str:
    """Prefer title, then event_title, then ticker (for matching)."""
    t = (m.get("title") or "").strip()
    if t:
        return t
    t = (m.get("event_title") or "").strip()
    if t:
        return t
    return (m.get("ticker") or "").strip()

def match_markets(
    poly_markets: List[Any],
    kalshi_markets: List[Any],
    min_similarity: float = 0.35,
) -> List[dict]:
    """
    Match Polymarket and Kalshi markets by question text similarity.
    Uses normalize_text() on both sides and difflib similarity on normalized strings.
    Returns list of {"poly_question", "kalshi_question", "score"}, sorted by score desc.
    Temporarily keeps best match per poly regardless of threshold so top 5 are visible for tuning.
    """
    matches: List[dict] = []
    for pm in poly_markets:
        poly_q = poly_text(pm)
        if not poly_q:
            continue
        poly_norm = normalize_text(poly_q)
        if not poly_norm:
            continue
        best_score = 0.0
        best_kalshi_q = ""
        best_km = None
        for km in kalshi_markets:
            kalshi_q = kalshi_text(km)
            if not kalshi_q:
                continue
            kalshi_norm = normalize_text(kalshi_q)
            if not kalshi_norm:
                continue
            score = similarity(poly_norm, kalshi_norm)
            if score > best_score:
                best_score = score
                best_kalshi_q = kalshi_q
                best_km = km
        if best_kalshi_q and best_km is not None:
            matches.append({
                "poly_question": poly_q,
                "kalshi_question": best_kalshi_q,
                "score": round(best_score, 4),
                "poly_market": pm,
                "kalshi_market": best_km,
            })
    matches.sort(key=lambda x: x["score"], reverse=True)
    return matches


def match_markets_two_stage(
    poly_markets: List[Any],
    kalshi_markets: List[Any],
    top_k: int = 200,
    min_similarity: float = 0.35,
) -> List[dict]:
    """
    Two-stage matching: Stage A (recall) uses cheap lexical_score to shortlist
    top_k Kalshi per poly; Stage B (precision) runs full difflib similarity only
    on the shortlist. Returns list of {poly_question, kalshi_question, score,
    poly_market, kalshi_market} (multiple per poly allowed), sorted by score desc.
    """
    kalshi_norms: List[Tuple[Any, str, str]] = []  # (km, kalshi_q, norm)
    for km in kalshi_markets:
        kalshi_q = kalshi_text(km)
        if not kalshi_q:
            continue
        norm = normalize_text(kalshi_q)
        if not norm:
            continue
        kalshi_norms.append((km, kalshi_q, norm))

    matches: List[dict] = []
    for pm in poly_markets:
        poly_q = poly_text(pm)
        if not poly_q:
            continue
        poly_norm = normalize_text(poly_q)
        if not poly_norm:
            continue
        # Stage A: lexical score, keep top_k
        scored: List[Tuple[float, Any, str, str]] = []
        for km, kalshi_q, kalshi_norm in kalshi_norms:
            lex = lexical_score(poly_norm, kalshi_norm)
            scored.append((lex, km, kalshi_q, kalshi_norm))
        scored.sort(key=lambda x: x[0], reverse=True)
        shortlist = scored[:top_k]
        # Stage B: full similarity on shortlist (all pairs get a score for ranking/debug)
        for _lex, km, kalshi_q, kalshi_norm in shortlist:
            score = similarity(poly_norm, kalshi_norm)
            matches.append({
                "poly_question": poly_q,
                "kalshi_question": kalshi_q,
                "score": round(score, 4),
                "poly_market": pm,
                "kalshi_market": km,
            })
    matches.sort(key=lambda x: x["score"], reverse=True)
    return matches
