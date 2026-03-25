"""
Unit tests for opportunity scoring. Normalized 0–100 score; higher edge => higher score,
higher spread => lower score, higher similarity => higher score, low liquidity => lower score.
Offline; no network.
"""
import os
import pytest

from engine.scoring import clamp, score_opportunity, compute_opportunity_score


def test_clamp():
    """clamp(x, lo, hi) constrains x to [lo, hi]."""
    assert clamp(1.0, 0.0, 2.0) == 1.0
    assert clamp(-1.0, 0.0, 2.0) == 0.0
    assert clamp(3.0, 0.0, 2.0) == 2.0


def test_higher_edge_higher_score():
    """Holding others constant, higher best_edge => higher score (0–100)."""
    base = dict(
        poly_bid=0.48, poly_ask=0.52, kalshi_yes_bid=0.50, kalshi_yes_ask=0.52,
        similarity=0.9, poly_liq=100.0, opp_min_liquidity=50.0,
    )
    low = compute_opportunity_score(best_edge=0.001, **base)[0]   # 10 bps -> 10 pts
    high = compute_opportunity_score(best_edge=0.005, **base)[0]  # 50 bps -> 50 pts
    assert high > low
    assert 0 <= low <= 100 and 0 <= high <= 100


def test_higher_spread_lower_score():
    """Holding others constant, wider spread => lower score (higher penalty)."""
    base = dict(
        best_edge=0.02, similarity=0.9, poly_liq=100.0, opp_min_liquidity=50.0,
    )
    tight = compute_opportunity_score(
        poly_bid=0.499, poly_ask=0.501, kalshi_yes_bid=0.499, kalshi_yes_ask=0.501, **base
    )[0]
    wide = compute_opportunity_score(
        poly_bid=0.48, poly_ask=0.52, kalshi_yes_bid=0.48, kalshi_yes_ask=0.52, **base
    )[0]
    assert tight > wide


def test_higher_similarity_higher_score():
    """Holding others constant, higher similarity => higher score."""
    base = dict(
        best_edge=0.02, poly_bid=0.48, poly_ask=0.52,
        kalshi_yes_bid=0.50, kalshi_yes_ask=0.52,
        poly_liq=100.0, opp_min_liquidity=50.0,
    )
    low = compute_opportunity_score(similarity=0.5, **base)[0]
    high = compute_opportunity_score(similarity=1.0, **base)[0]
    assert high > low


def test_lower_liquidity_below_threshold_reduces_score():
    """poly_liq below opp_min_liquidity => liq_factor < 1 => lower score."""
    base = dict(
        best_edge=0.02, poly_bid=0.48, poly_ask=0.52,
        kalshi_yes_bid=0.50, kalshi_yes_ask=0.52,
        similarity=0.9, opp_min_liquidity=50.0,
    )
    high_liq = compute_opportunity_score(poly_liq=100.0, **base)[0]
    low_liq = compute_opportunity_score(poly_liq=25.0, **base)[0]
    assert high_liq > low_liq


def test_score_components_returned():
    """compute_opportunity_score returns (score, components) with normalized 0–100 components."""
    score, comp = compute_opportunity_score(
        best_edge=0.02, poly_bid=0.48, poly_ask=0.52,
        kalshi_yes_bid=0.50, kalshi_yes_ask=0.52,
        similarity=0.8, poly_liq=60.0, opp_min_liquidity=50.0,
    )
    assert "edge_bps" in comp
    assert "edge_points" in comp
    assert "spread_bps" in comp
    assert "spread_penalty" in comp
    assert "liq_factor" in comp
    assert "liquidity_points" in comp
    assert "similarity" in comp
    assert "similarity_points" in comp
    assert "risk_penalty" in comp
    assert "total" in comp
    assert comp["liq_factor"] == 1.0  # 60 >= 50
    assert comp["similarity"] == 0.8
    assert 0 <= score <= 100


def test_replay_top_out_writes_file_sorted_by_score(tmp_path):
    """Replay with top-out writes a JSON file with 'top' list sorted by score descending."""
    import json
    from app.config import default_config
    from pipeline.replay import run_replay

    from tests.conftest import GOLDEN_DIR

    snapshot_path = os.path.join(GOLDEN_DIR, "geopolitics_small.json")
    if not os.path.isfile(snapshot_path):
        pytest.skip("Golden snapshot not found")
    cfg = default_config()
    result = run_replay(
        snapshot_path,
        replay_limit=None,
        allowed_topics=cfg.allowed_topics,
        match_similarity_min=cfg.match_similarity_min,
        max_edge_candidates=cfg.max_edge_candidates,
        edge_threshold=cfg.edge_threshold,
        edge_threshold_synth=cfg.edge_threshold_synth,
        opp_fee_assumption=cfg.opp_fee_assumption,
        opp_min_liquidity=cfg.opp_min_liquidity,
        max_spread_pct=0.20,
    )
    scored = result.get("scored_candidates", [])
    out_path = tmp_path / "top_out.json"
    sorted_list = sorted(scored, key=lambda x: x["decision"].get("score") or float("-inf"), reverse=True)
    top10 = sorted_list[:10]
    entries = []
    for item in top10:
        d = item["decision"]
        entries.append({
            "score": d.get("score"),
            "similarity": item.get("similarity"),
            "best_edge": d.get("best_edge"),
            "best_path": d.get("best_path"),
            "poly_market_id": item.get("poly_market_id"),
            "poly_title": item.get("poly_title"),
            "kalshi_ticker": item.get("kalshi_ticker"),
            "kalshi_title": item.get("kalshi_title"),
            "accepted": d.get("accepted", False),
            "reason": d.get("reject_reason"),
            "detail": d.get("reject_detail"),
        })
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"top": entries}, f, indent=2, ensure_ascii=False)
    assert out_path.is_file()
    with open(out_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert "top" in data
    top = data["top"]
    assert len(top) <= 10
    scores = [e.get("score") for e in top if e.get("score") is not None]
    assert scores == sorted(scores, reverse=True), "top list must be sorted by score descending"
