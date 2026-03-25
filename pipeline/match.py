"""
Match phase: topic bucketing, topic filtering, plausibility, and match_markets.
Returns match candidates; caller is responsible for prints.
Optional: combine text similarity with embedding similarity when use_embeddings is True.
"""
import logging
import re

from utils.match import match_markets, match_markets_two_stage, poly_text, kalshi_text, normalize_text
from pipeline.blocking import should_block

_log = logging.getLogger(__name__)

# Topic keywords (lowercased) for classify_topic
_TOPIC_RULES = [
    (["ipo", "public", "s-1"], "ipo"),
    (["president", "election", "nomination", "prime minister", "senate", "governor", "congress", "parliament", "chancellor"], "politics"),
    (["bitcoin", "btc", "ethereum", "crypto"], "crypto"),
    (["ukraine", "russia", "taiwan", "ceasefire", "war"], "geopolitics"),
    (["nba", "nfl", "nhl", "mlb", "world cup", "stanley cup"], "sports"),
]

MATCH_STOPWORDS = frozenset({"the", "a", "an", "will", "be", "to", "of", "in", "before", "by", "end", "for", "win", "first"})


def classify_topic(text: str) -> str:
    """Classify text into a topic bucket for same-topic matching. Returns 'other' if no rule matches."""
    if not text or not isinstance(text, str):
        return "other"
    t = text.lower()
    for keywords, topic in _TOPIC_RULES:
        if any(kw in t for kw in keywords):
            return topic
    return "other"


def classify_politics_subtopic(text: str) -> str:
    """Politics-only subtopic for same-subtopic matching. Returns 'politics_other' if no rule matches."""
    if not text or not isinstance(text, str):
        return "politics_other"
    t = text.lower()
    if "president of the united states" in t or ("united states" in t and "president" in t):
        return "us_president"
    if "democratic" in t and "nomination" in t:
        return "us_nomination"
    if "russia" in t or "putin" in t:
        return "russia"
    if "prime minister" in t:
        return "pm"
    return "politics_other"


def _keywords(text: str) -> set[str]:
    """Extract keywords: split on non-letters, keep length>=5, drop stopwords (lowercase)."""
    if not text or not isinstance(text, str):
        return set()
    words = re.findall(r"[a-zA-Z]+", text.lower())
    return {w for w in words if len(w) >= 5 and w not in MATCH_STOPWORDS}


def _has_obvious_blanks(text: str) -> bool:
    """True if text has obvious blanks (e.g. double space, 'Will  become')."""
    if not text:
        return False
    return "  " in text or re.search(r"\bWill\s{2,}\w", text, re.IGNORECASE) is not None


def _years_in_text(text: str) -> list[int]:
    """Return list of 4-digit years (20xx) found in text."""
    if not text:
        return []
    return [int(m) for m in re.findall(r"\b(20\d{2})\b", text)]


def _is_far_future_phrase(text: str) -> bool:
    """True if text suggests far-future (e.g. before 2045, 2040+)."""
    if not text:
        return False
    t = text.lower()
    if re.search(r"\b(?:before|by)\s+20[4-9]\d", t):
        return True
    years = _years_in_text(text)
    return any(y >= 2040 for y in years)


def _is_near_term_phrase(text: str) -> bool:
    """True if text suggests near term (e.g. by end of 2026, 2025)."""
    if not text:
        return False
    t = text.lower()
    if re.search(r"\b(?:by\s+)?(?:end\s+of\s+)?20[12][0-9]\b", t):
        return True
    years = _years_in_text(text)
    return any(y <= 2030 for y in years)


def is_plausible_match(
    poly_question: str,
    kalshi_question: str,
    similarity: float,
    *,
    kalshi_raw_title: str | None = None,
    topic: str | None = None,
    match_similarity_min: float = 0.65,
) -> bool:
    """
    Sanity filter for Polymarket–Kalshi match.
    Timeframe incompatibility always rejects. Similarity floor: 0.55 if topic is non-"other", else match_similarity_min.
    Then: similarity >= 0.85 -> accept; else keyword overlap or obvious-blank relax.
    """
    min_sim = 0.55 if (topic and topic != "other") else match_similarity_min
    if similarity is None or similarity < min_sim:
        return False
    poly_s = poly_question or ""
    kalshi_s = kalshi_question or ""
    kalshi_raw = (kalshi_raw_title or kalshi_s).strip()

    poly_years = _years_in_text(poly_s)
    kalshi_years = _years_in_text(kalshi_s)
    if poly_years and kalshi_years:
        if any(y >= 2040 for y in poly_years) and any(y <= 2030 for y in kalshi_years):
            return False
        if any(y >= 2040 for y in kalshi_years) and any(y <= 2030 for y in poly_years):
            return False
    if _is_far_future_phrase(poly_s) and _is_near_term_phrase(kalshi_s):
        return False
    if _is_far_future_phrase(kalshi_s) and _is_near_term_phrase(poly_s):
        return False

    if similarity >= 0.85:
        return True

    poly_kw = _keywords(poly_s)
    kalshi_kw = _keywords(kalshi_s)
    if len(poly_kw & kalshi_kw) >= 1:
        return True

    if _has_obvious_blanks(kalshi_raw) and similarity >= 0.70:
        return True

    return False


def _enrich_similarity(
    matches: list,
    *,
    use_embeddings: bool = False,
    embed_model: str = "all-MiniLM-L6-v2",
    text_weight: float = 0.5,
    embed_weight: float = 0.5,
) -> None:
    """
    In-place: set similarity_text, similarity_embed (or None), similarity_total on each match;
    set score = similarity_total for downstream. If embeddings disabled or failed, similarity_total = similarity_text.
    """
    for m in matches:
        sim_text = m.get("score")
        if sim_text is None:
            sim_text = 0.0
        m["similarity_text"] = round(sim_text, 4)
        m["similarity_embed"] = None
        m["similarity_total"] = round(sim_text, 4)
        m["match_score"] = m["similarity_total"]
        m.pop("score", None)

    if not use_embeddings:
        return
    try:
        from utils.embeddings import embed_texts, cosine_sim_01
    except Exception:
        return
    poly_texts = [m.get("poly_question") or "" for m in matches]
    kalshi_texts = [m.get("kalshi_question") or "" for m in matches]
    vecs_poly = embed_texts(poly_texts, model_name=embed_model)
    vecs_kalshi = embed_texts(kalshi_texts, model_name=embed_model)
    if vecs_poly is None or vecs_kalshi is None:
        return
    if len(vecs_poly) != len(matches) or len(vecs_kalshi) != len(matches):
        return
    for i, m in enumerate(matches):
        sim_embed = cosine_sim_01(vecs_poly[i], vecs_kalshi[i])
        sim_total = text_weight * m["similarity_text"] + embed_weight * sim_embed
        m["similarity_embed"] = round(sim_embed, 4)
        m["similarity_total"] = round(sim_total, 4)
        m["match_score"] = m["similarity_total"]
        m.pop("score", None)
    matches.sort(key=lambda x: x["match_score"], reverse=True)


def _apply_blocking(
    matches: list,
    *,
    enable_blocking: bool = True,
) -> tuple[list, int]:
    """
    Set blocked, block_reason on each match; return (non_blocked_matches, blocked_count).
    If enable_blocking is False, mark all as not blocked and return (matches, 0).
    """
    if not enable_blocking:
        for m in matches:
            m["blocked"] = False
            m["block_reason"] = None
        return (matches, 0)
    blocked_count = 0
    non_blocked: list = []
    for m in matches:
        poly_q = m.get("poly_question") or ""
        kalshi_q = m.get("kalshi_question") or ""
        blocked, reason = should_block(poly_q, kalshi_q)
        m["blocked"] = blocked
        m["block_reason"] = reason
        if blocked:
            blocked_count += 1
            _log.debug("[MATCH BLOCKED] reason=%s poly=%s kalshi=%s", reason, poly_q[:80], kalshi_q[:80])
        else:
            non_blocked.append(m)
    return (non_blocked, blocked_count)


def _build_debug_candidates(
    all_candidates: list,
    match_similarity_min: float,
    top_n: int = 50,
) -> list:
    """Build top_n candidate pairs by match_score with final_decision and reject_reason for match-debug report."""
    sorted_all = sorted(all_candidates, key=lambda x: (x.get("match_score") or 0.0), reverse=True)
    top = sorted_all[:top_n]
    out = []
    for m in top:
        score = m.get("match_score") or 0.0
        blocked = m.get("blocked", False)
        block_reason = m.get("block_reason")
        passed_topic = True  # already in-topic bucket
        passed_blocks = not blocked
        passed_sim = score >= match_similarity_min
        if passed_blocks and passed_sim:
            final_decision = "matched"
            reject_reason = None
        else:
            final_decision = "rejected"
            if blocked:
                reject_reason = block_reason or "blocked_rule"
            elif not passed_sim:
                reject_reason = "below_similarity"
            else:
                reject_reason = "blocked_rule"
        pm = m.get("poly_market") or {}
        km = m.get("kalshi_market") or {}
        out.append({
            "poly_market_id": (pm.get("condition_id") or pm.get("id") or "").strip() or None,
            "poly_title": (pm.get("question") or pm.get("title") or "").strip() or None,
            "poly_topic": m.get("poly_topic"),
            "kalshi_ticker": (km.get("ticker") or km.get("market_ticker") or "").strip() or None,
            "kalshi_title": (km.get("raw_title") or km.get("title") or "").strip() or None,
            "kalshi_topic": m.get("kalshi_topic"),
            "text_similarity": m.get("similarity_text"),
            "embed_similarity": m.get("similarity_embed"),
            "passed_topic_filter": passed_topic,
            "passed_block_rules": passed_blocks,
            "passed_similarity_threshold": passed_sim,
            "final_decision": final_decision,
            "reject_reason": reject_reason,
        })
    return out


def perform_matching(
    poly_markets: list,
    kalshi_markets: list,
    *,
    allowed_topics: set | frozenset = frozenset({"geopolitics"}),
    match_similarity_min: float = 0.65,
    use_embeddings: bool = False,
    embed_model: str = "all-MiniLM-L6-v2",
    text_weight: float = 0.5,
    embed_weight: float = 0.5,
    enable_blocking: bool = True,
    match_topk: int = 0,
    match_debug_path: str | None = None,
) -> dict:
    """
    Bucket by topic, filter by allowed_topics, run match_markets per topic (and politics subtopic), sort by match_score.
    After similarity enrichment, apply blocking rules; excluded pairs are counted in blocked_count.
    Returns dict: matches (non-blocked only), blocked_count, poly_per_topic, ...
    """
    poly_by_topic: dict[str, list] = {}
    kalshi_by_topic: dict[str, list] = {}
    for pm in poly_markets:
        t = classify_topic(poly_text(pm))
        poly_by_topic.setdefault(t, []).append(pm)
    for km in kalshi_markets:
        t = classify_topic(kalshi_text(km))
        kalshi_by_topic.setdefault(t, []).append(km)
    poly_per_topic = {t: len(poly_by_topic[t]) for t in poly_by_topic}
    kalshi_per_topic = {t: len(kalshi_by_topic[t]) for t in kalshi_by_topic}
    total_pairs = len(poly_markets) * len(kalshi_markets) if kalshi_markets else 0
    in_topic_pairs = sum(len(poly_by_topic[t]) * len(kalshi_by_topic.get(t, [])) for t in poly_by_topic)
    skipped_topic_mismatch = total_pairs - in_topic_pairs

    skipped_disallowed_topic = sum(
        len(poly_by_topic[t]) * len(kalshi_by_topic.get(t, []))
        for t in poly_by_topic if t not in allowed_topics
    )

    poly_politics_by_subtopic: dict[str, list] = {}
    kalshi_politics_by_subtopic: dict[str, list] = {}
    if "politics" in poly_by_topic:
        for pm in poly_by_topic["politics"]:
            st = classify_politics_subtopic(poly_text(pm))
            poly_politics_by_subtopic.setdefault(st, []).append(pm)
    if "politics" in kalshi_by_topic:
        for km in kalshi_by_topic["politics"]:
            st = classify_politics_subtopic(kalshi_text(km))
            kalshi_politics_by_subtopic.setdefault(st, []).append(km)
    poly_politics_subtopic_counts = {st: len(poly_politics_by_subtopic[st]) for st in poly_politics_by_subtopic}
    kalshi_politics_subtopic_counts = {st: len(kalshi_politics_by_subtopic[st]) for st in kalshi_politics_by_subtopic}
    politics_pairs_total = len(poly_by_topic.get("politics", [])) * len(kalshi_by_topic.get("politics", []))
    politics_pairs_compared = sum(
        len(poly_politics_by_subtopic.get(st, [])) * len(kalshi_politics_by_subtopic.get(st, []))
        for st in poly_politics_by_subtopic if st != "politics_other"
    )
    skipped_politics_subtopic_mismatch = politics_pairs_total - politics_pairs_compared

    def _run_match(poly_list: list, kalshi_list: list) -> list:
        if match_topk and match_topk > 0:
            return match_markets_two_stage(poly_list, kalshi_list, top_k=match_topk)
        return match_markets(poly_list, kalshi_list)

    matches: list = []
    for topic in poly_by_topic:
        if topic not in allowed_topics:
            continue
        kalshi_list = kalshi_by_topic.get(topic, [])
        if not kalshi_list:
            continue
        if topic == "politics":
            for subtopic in poly_politics_by_subtopic:
                if subtopic == "politics_other":
                    continue
                kalshi_sub = kalshi_politics_by_subtopic.get(subtopic, [])
                if not kalshi_sub:
                    continue
                sub_matches = _run_match(poly_politics_by_subtopic[subtopic], kalshi_sub)
                for sm in sub_matches:
                    sm["poly_topic"] = topic
                    sm["kalshi_topic"] = topic
                    sm["poly_politics_subtopic"] = subtopic
                    sm["kalshi_politics_subtopic"] = subtopic
                matches.extend(sub_matches)
        else:
            sub_matches = _run_match(poly_by_topic[topic], kalshi_list)
            for sm in sub_matches:
                sm["poly_topic"] = topic
                sm["kalshi_topic"] = topic
            matches.extend(sub_matches)
    matches.sort(key=lambda x: x["score"], reverse=True)  # score from match_markets; becomes match_score after enrich
    _enrich_similarity(
        matches,
        use_embeddings=use_embeddings,
        embed_model=embed_model,
        text_weight=text_weight,
        embed_weight=embed_weight,
    )
    all_candidates = list(matches)
    matches, blocked_count = _apply_blocking(matches, enable_blocking=enable_blocking)

    result = {
        "matches": matches,
        "blocked_count": blocked_count,
        "poly_per_topic": poly_per_topic,
        "kalshi_per_topic": kalshi_per_topic,
        "skipped_disallowed_topic": skipped_disallowed_topic,
        "skipped_politics_subtopic_mismatch": skipped_politics_subtopic_mismatch,
        "skipped_topic_mismatch": skipped_topic_mismatch,
        "poly_politics_subtopic_counts": poly_politics_subtopic_counts,
        "kalshi_politics_subtopic_counts": kalshi_politics_subtopic_counts,
    }
    if match_debug_path:
        result["debug_candidates"] = _build_debug_candidates(
            all_candidates, match_similarity_min, top_n=50
        )
    return result


def build_candidates(
    poly_markets: list,
    kalshi_markets: list,
    *,
    allowed_topics: set | frozenset = frozenset({"geopolitics"}),
    match_similarity_min: float = 0.65,
    use_embeddings: bool = False,
    embed_model: str = "all-MiniLM-L6-v2",
    text_weight: float = 0.5,
    embed_weight: float = 0.5,
    enable_blocking: bool = True,
    match_topk: int = 0,
    match_debug_path: str | None = None,
) -> dict:
    """Same as perform_matching: topic bucketing + match_markets (or two-stage when match_topk>0); returns dict with matches and stats."""
    return perform_matching(
        poly_markets,
        kalshi_markets,
        allowed_topics=allowed_topics,
        match_similarity_min=match_similarity_min,
        use_embeddings=use_embeddings,
        embed_model=embed_model,
        text_weight=text_weight,
        embed_weight=embed_weight,
        enable_blocking=enable_blocking,
        match_topk=match_topk,
        match_debug_path=match_debug_path,
    )
