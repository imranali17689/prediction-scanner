"""
Golden replay regression tests.
Run replay on committed snapshots and compare metrics to baseline.
No network; replay only.
"""
import json
import os

import pytest

from app.config import default_config
from engine.metrics import compute_metrics, metrics_for_baseline
from pipeline.replay import run_replay

from tests.conftest import GOLDEN_DIR, ROOT


def _golden_snapshot_path(name: str) -> str:
    return os.path.join(GOLDEN_DIR, f"{name}.json")


def _golden_baseline_path(name: str) -> str:
    return os.path.join(GOLDEN_DIR, f"{name}.metrics.json")


def _load_baseline(name: str) -> dict:
    path = _golden_baseline_path(name)
    if not os.path.isfile(path):
        pytest.skip(f"Baseline not found: {path}")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _run_replay_and_metrics(name: str) -> dict:
    cfg = default_config()
    snapshot_path = _golden_snapshot_path(name)
    if not os.path.isfile(snapshot_path):
        pytest.skip(f"Golden snapshot not found: {snapshot_path}")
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
    )
    metrics = compute_metrics(
        total_candidates=len(result["match_result"]["matches"]),
        evaluated_matches=result["evaluated_matches"],
        accepted_records=result["accepted_records"],
        rejected_records=result["rejected_records"],
        opportunities=result["opportunities"],
        run_stats=result["run_stats"],
        timing_sec=result["timing_sec"],
        quote_status_histogram_by_provider=result.get("quote_status_histogram_by_provider"),
    )
    return metrics_for_baseline(metrics)


def _assert_metrics_equal(baseline: dict, computed: dict) -> None:
    """Exact match: computed is already rounded via metrics_for_baseline."""
    assert set(computed.keys()) >= set(baseline.keys()), "computed missing keys from baseline"
    for key in baseline:
        assert key in computed, f"missing key: {key}"
        assert baseline[key] == computed[key], f"{key}: baseline != computed"


@pytest.mark.parametrize(
    "name",
    [
        "minimal",
        "geopolitics_small",
        "semantic_match_small",
        "blocked_year_mismatch",
        "kalshi_one_sided_illiquid",
    ],
)
def test_replay_golden(name: str) -> None:
    """Run replay on golden snapshot and compare metrics to baseline."""
    baseline = _load_baseline(name)
    computed = _run_replay_and_metrics(name)
    _assert_metrics_equal(baseline, computed)


def test_replay_golden_semantic_match_small_expectations() -> None:
    """semantic_match_small: expects evaluated==1 (or candidates==1) and blocked_count==0."""
    computed = _run_replay_and_metrics("semantic_match_small")
    assert computed["evaluated_matches"] == 1
    assert computed.get("blocked_count", 0) == 0
    assert computed["total_candidates"] == 1


def test_replay_golden_blocked_year_mismatch_expectations() -> None:
    """blocked_year_mismatch: expects evaluated==0 and blocked_count==1."""
    computed = _run_replay_and_metrics("blocked_year_mismatch")
    assert computed["evaluated_matches"] == 0
    assert computed.get("blocked_count") == 1


def test_replay_golden_kalshi_one_sided_illiquid_expectations() -> None:
    """kalshi_one_sided_illiquid: expects evaluated==1, rejected==1, reason illiquid + detail one_sided_orderbook."""
    cfg = default_config()
    snapshot_path = _golden_snapshot_path("kalshi_one_sided_illiquid")
    if not os.path.isfile(snapshot_path):
        pytest.skip("Golden snapshot not found: kalshi_one_sided_illiquid.json")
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
    )
    assert result["evaluated_matches"] == 1
    assert len(result["rejected_records"]) == 1
    rec = result["rejected_records"][0]
    assert rec.get("reason") == "illiquid"
    assert "one_sided_orderbook" in (rec.get("detail") or "")
    assert rec.get("provider") == "kalshi"


def test_no_network_guard() -> None:
    """Ensure network is blocked during tests (socket raises)."""
    from tests.conftest import BlockNetwork
    import socket
    try:
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    except BlockNetwork:
        return
    pytest.fail("Expected BlockNetwork when creating socket; network guard may be inactive.")
