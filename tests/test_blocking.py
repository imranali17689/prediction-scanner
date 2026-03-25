"""
Unit and integration tests for blocking rules. Offline; synthetic titles.
"""
import pytest

from pipeline.blocking import (
    extract_years,
    extract_entities,
    classify_question_type,
    should_block,
)
from pipeline.match import build_candidates


def test_extract_years():
    assert extract_years("Will X happen by 2025?") == {2025}
    assert extract_years("By 2027 or before 2030") == {2027, 2030}
    assert extract_years("No years here") == set()
    assert extract_years("") == set()


def test_should_block_year_mismatch():
    """Year mismatch: both have years, intersection empty => block."""
    blocked, reason = should_block(
        "Will Russia win by 2025?",
        "Will Russia win by 2028?",
    )
    assert blocked is True
    assert reason == "year_mismatch"


def test_should_block_entity_mismatch():
    """Entity mismatch: both have >=2 entities, Jaccard < 0.2 => block."""
    blocked, reason = should_block(
        "Ramp vs Brex IPO",
        "SpaceX vs Tesla IPO",
    )
    assert blocked is True
    assert reason == "entity_mismatch"


def test_should_block_question_type_mismatch():
    """Question type mismatch: first_to vs by_date => block."""
    blocked, reason = should_block(
        "Which company will IPO first?",
        "Will Acme Corp IPO by 2027?",
    )
    assert blocked is True
    assert reason == "question_type_mismatch"


def test_should_not_block_same_year():
    blocked, reason = should_block(
        "Will X happen by 2025?",
        "Will X happen in 2025?",
    )
    assert blocked is False
    assert reason is None


def test_should_not_block_entity_overlap():
    """Same entities => no entity_mismatch."""
    blocked, reason = should_block(
        "Will Russia win?",
        "Will Russia win the war?",
    )
    assert blocked is False
    assert reason is None


def test_classify_question_type():
    assert classify_question_type("Which company will IPO first?") == "first_to"
    assert classify_question_type("Will X happen by 2027?") == "by_date"
    assert classify_question_type("Will Team A win?") in ("winner", "will_happen")
    assert classify_question_type("Random other question") == "other"


def test_build_candidates_with_blocking_returns_fewer_matches():
    """With blocking enabled, build_candidates returns fewer matches for a fixture that includes blockable pairs."""
    # One poly matching two kalshi: one same year (keep), one different year (block)
    poly = [
        {"question": "Will Russia win by 2025?", "title": "Will Russia win by 2025?"},
        {"question": "Will Russia win by 2028?", "title": "Will Russia win by 2028?"},
    ]
    kalshi = [
        {"title": "Will Russia win by 2025?", "ticker": "RUS2025"},
        {"title": "Will Russia win by 2028?", "ticker": "RUS2028"},
    ]
    result_no_block = build_candidates(
        poly,
        kalshi,
        allowed_topics=frozenset({"geopolitics"}),
        match_similarity_min=0.35,
        enable_blocking=False,
    )
    result_block = build_candidates(
        poly,
        kalshi,
        allowed_topics=frozenset({"geopolitics"}),
        match_similarity_min=0.35,
        enable_blocking=True,
    )
    # Without blocking we get 2 matches (poly 2025->kalshi 2025, poly 2028->kalshi 2028)
    # With blocking we still get 2 matches because each pair has same year - no cross-year pair in this setup
    # So create a setup where we have one poly "by 2025" and one kalshi "by 2028" as best match for that poly
    poly2 = [{"question": "Will Ukraine win by 2025?", "title": "Will Ukraine win by 2025?"}]
    kalshi2 = [
        {"title": "Will Ukraine win by 2025?", "ticker": "UKR2025"},
        {"title": "Will Ukraine win by 2028?", "ticker": "UKR2028"},
    ]
    r_nb = build_candidates(poly2, kalshi2, allowed_topics=frozenset({"geopolitics"}), match_similarity_min=0.35, enable_blocking=False)
    r_b = build_candidates(poly2, kalshi2, allowed_topics=frozenset({"geopolitics"}), match_similarity_min=0.35, enable_blocking=True)
    # Best match for "Ukraine 2025" is "Ukraine 2025" (same year) - so one match in both cases
    # To get fewer with blocking we need poly "2025" to match kalshi "2028" as best text match - then block
    # So: poly "Will X by 2025?" and kalshi only "Will X by 2028?" - text similarity high but year blocks
    poly3 = [{"question": "Will ceasefire happen by 2025?", "title": "Will ceasefire happen by 2025?"}]
    kalshi3 = [{"title": "Will ceasefire happen by 2028?", "ticker": "CEASE2028"}]
    r_nb3 = build_candidates(poly3, kalshi3, allowed_topics=frozenset({"geopolitics"}), match_similarity_min=0.35, enable_blocking=False)
    r_b3 = build_candidates(poly3, kalshi3, allowed_topics=frozenset({"geopolitics"}), match_similarity_min=0.35, enable_blocking=True)
    assert len(r_nb3["matches"]) == 1
    assert len(r_b3["matches"]) == 0
    assert r_b3.get("blocked_count") == 1
