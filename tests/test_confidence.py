"""
Unit tests for rule-based confidence tier assignment.
"""
import pytest

from engine.confidence import assign_confidence_tier


def test_high_confidence_all_conditions_met():
    """All thresholds met and no risk flags -> high."""
    tier, details = assign_confidence_tier(
        score=75.0,
        similarity=0.90,
        liq_factor=0.85,
        spread_bps=80.0,
        risk_flags={"one_sided": False, "stale": False, "missing_side": False},
    )
    assert tier == "high"
    assert "reasons" in details
    assert "thresholds" in details
    assert "inputs" in details
    assert details["inputs"]["score"] == 75.0
    assert details["inputs"]["similarity"] == 0.9


def test_medium_confidence_score_below_high():
    """Score/similarity/liq/spread at medium level, no risk -> medium."""
    tier, details = assign_confidence_tier(
        score=50.0,
        similarity=0.75,
        liq_factor=0.60,
        spread_bps=200.0,
        risk_flags={"one_sided": False, "stale": False, "missing_side": False},
    )
    assert tier == "medium"
    assert "score_below_high" in details["reasons"] or "medium_thresholds_met" in details["reasons"]


def test_medium_confidence_one_mild_risk_one_sided():
    """Medium thresholds with one_sided only (mild risk) -> medium."""
    tier, _ = assign_confidence_tier(
        score=55.0,
        similarity=0.78,
        liq_factor=0.65,
        spread_bps=150.0,
        risk_flags={"one_sided": True, "stale": False, "missing_side": False},
    )
    assert tier == "medium"


def test_low_confidence_missing_side():
    """missing_side=True -> low regardless of score."""
    tier, details = assign_confidence_tier(
        score=80.0,
        similarity=0.90,
        liq_factor=0.90,
        spread_bps=50.0,
        risk_flags={"one_sided": True, "stale": False, "missing_side": True},
    )
    assert tier == "low"
    assert "missing_side=True" in details["reasons"]


def test_low_confidence_score_below_medium():
    """Score below 45 -> low."""
    tier, details = assign_confidence_tier(
        score=40.0,
        similarity=0.75,
        liq_factor=0.60,
        spread_bps=200.0,
        risk_flags={"one_sided": False, "stale": False, "missing_side": False},
    )
    assert tier == "low"
    assert "score_below_medium" in details["reasons"]


def test_low_confidence_multiple_risk_flags():
    """Both one_sided and stale -> low (multiple risk flags)."""
    tier, details = assign_confidence_tier(
        score=55.0,
        similarity=0.78,
        liq_factor=0.65,
        spread_bps=150.0,
        risk_flags={"one_sided": True, "stale": True, "missing_side": False},
    )
    assert tier == "low"
    assert "multiple_risk_flags" in details["reasons"]


def test_low_confidence_spread_above_medium():
    """Spread above 250 bps -> low."""
    tier, details = assign_confidence_tier(
        score=50.0,
        similarity=0.75,
        liq_factor=0.60,
        spread_bps=300.0,
        risk_flags={"one_sided": False, "stale": False, "missing_side": False},
    )
    assert tier == "low"
    assert "spread_above_medium" in details["reasons"]


def test_details_structure():
    """confidence_details has reasons, thresholds, inputs."""
    _, details = assign_confidence_tier(
        score=70.0,
        similarity=0.85,
        liq_factor=0.80,
        spread_bps=100.0,
        risk_flags={"one_sided": False, "stale": False, "missing_side": False},
    )
    assert isinstance(details["reasons"], list)
    assert "high" in details["thresholds"]
    assert "medium" in details["thresholds"]
    assert details["thresholds"]["high"]["score"] == 70.0
    assert details["thresholds"]["medium"]["score"] == 45.0
    assert details["inputs"]["liq_factor"] == 0.8
    assert details["inputs"]["spread_bps"] == 100.0


def test_medium_stale_only():
    """Medium thresholds with stale only (mild risk) -> medium."""
    tier, _ = assign_confidence_tier(
        score=50.0,
        similarity=0.74,
        liq_factor=0.55,
        spread_bps=200.0,
        risk_flags={"one_sided": False, "stale": True, "missing_side": False},
    )
    assert tier == "medium"


def test_evaluate_pipeline_attaches_confidence_tier():
    """Evaluation pipeline attaches confidence_tier and confidence_details to each decision."""
    import os
    from app.config import default_config
    from pipeline.replay import run_replay
    from tests.conftest import GOLDEN_DIR

    snapshot_path = os.path.join(GOLDEN_DIR, "geopolitics_small.json")
    if not os.path.isfile(snapshot_path):
        pytest.skip("Golden snapshot not found")
    cfg = default_config()
    result = run_replay(
        snapshot_path,
        replay_limit=3,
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
    for item in scored:
        d = item.get("decision") or {}
        assert "confidence_tier" in d, "decision should have confidence_tier"
        assert d["confidence_tier"] in ("high", "medium", "low")
        assert "confidence_details" in d
        details = d["confidence_details"]
        assert "reasons" in details
        assert "inputs" in details
