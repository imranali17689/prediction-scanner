"""
Unit tests for evaluation liquidity checks: missing sides -> illiquid,
spread_too_wide -> illiquid, low_depth -> illiquid. Order of checks and Settings thresholds.
Offline; no network.
"""
import pytest

from pipeline.evaluate import _debug_opp_decision


def test_missing_kalshi_yes_ask_rejects_illiquid_one_sided_orderbook():
    """Missing Kalshi yes_ask (one-sided book) -> reason=illiquid, detail=one_sided_orderbook."""
    kalshi_q = {"yes_bid": 0.50, "yes_ask": None, "no_bid": None, "no_ask": None}
    out = _debug_opp_decision(
        poly_bid=0.48,
        poly_ask=0.52,
        poly_mid=0.50,
        poly_liq=100.0,
        kalshi_q=kalshi_q,
        threshold=-1.0,
        synthetic=False,
        opp_min_liquidity=50.0,
        max_spread_pct=0.20,
    )
    assert out["accepted"] is False
    assert out["reject_reason"] == "illiquid"
    assert out["reject_detail"] == "one_sided_orderbook"


def test_missing_poly_bid_rejects_illiquid_missing_side():
    """Missing poly_bid -> reason=illiquid, detail=missing_side:poly_bid."""
    kalshi_q = {"yes_bid": 0.50, "yes_ask": 0.52}
    out = _debug_opp_decision(
        poly_bid=None,
        poly_ask=0.52,
        poly_mid=0.50,
        poly_liq=100.0,
        kalshi_q=kalshi_q,
        threshold=-1.0,
        synthetic=False,
        opp_min_liquidity=50.0,
        max_spread_pct=0.20,
    )
    assert out["accepted"] is False
    assert out["reject_reason"] == "illiquid"
    assert "missing_side:" in out["reject_detail"]
    assert "poly_bid" in out["reject_detail"]


def test_spread_too_wide_poly_rejects_illiquid():
    """Poly spread > max_spread_pct -> reason=illiquid, detail=spread_too_wide."""
    kalshi_q = {"yes_bid": 0.50, "yes_ask": 0.52}
    out = _debug_opp_decision(
        poly_bid=0.10,
        poly_ask=0.35,  # spread 0.25 > 0.20
        poly_mid=0.225,
        poly_liq=100.0,
        kalshi_q=kalshi_q,
        threshold=-1.0,
        synthetic=False,
        opp_min_liquidity=50.0,
        max_spread_pct=0.20,
    )
    assert out["accepted"] is False
    assert out["reject_reason"] == "illiquid"
    assert out["reject_detail"] == "spread_too_wide"


def test_spread_too_wide_kalshi_rejects_illiquid():
    """Kalshi YES spread > max_spread_pct -> reason=illiquid, detail=spread_too_wide."""
    kalshi_q = {"yes_bid": 0.10, "yes_ask": 0.36}  # spread 0.26 > 0.20
    out = _debug_opp_decision(
        poly_bid=0.20,
        poly_ask=0.25,
        poly_mid=0.225,
        poly_liq=100.0,
        kalshi_q=kalshi_q,
        threshold=-1.0,
        synthetic=False,
        opp_min_liquidity=50.0,
        max_spread_pct=0.20,
    )
    assert out["accepted"] is False
    assert out["reject_reason"] == "illiquid"
    assert out["reject_detail"] == "spread_too_wide"


def test_low_depth_rejects_illiquid():
    """poly_liq < opp_min_liquidity -> reason=illiquid, detail=low_depth."""
    kalshi_q = {"yes_bid": 0.50, "yes_ask": 0.52}
    out = _debug_opp_decision(
        poly_bid=0.48,
        poly_ask=0.52,
        poly_mid=0.50,
        poly_liq=30.0,  # below 50
        kalshi_q=kalshi_q,
        threshold=-1.0,
        synthetic=False,
        opp_min_liquidity=50.0,
        max_spread_pct=0.20,
    )
    assert out["accepted"] is False
    assert out["reject_reason"] == "illiquid"
    assert out["reject_detail"] == "low_depth"


def test_liquidity_checks_before_edge():
    """With all sides present, tight spread, enough depth: edge is computed (may still reject on threshold)."""
    kalshi_q = {"yes_bid": 0.50, "yes_ask": 0.52}
    out = _debug_opp_decision(
        poly_bid=0.48,
        poly_ask=0.52,
        poly_mid=0.50,
        poly_liq=100.0,
        kalshi_q=kalshi_q,
        threshold=-1.0,
        synthetic=False,
        opp_min_liquidity=50.0,
        max_spread_pct=0.20,
    )
    assert out["best_edge"] is not None
    assert out["best_path"] in ("BUY_POLY_YES_SELL_KALSHI_YES", "SELL_POLY_YES_BUY_KALSHI_YES")
    # This pair has negative fee-adjusted edge so should reject on fee_adjusted_negative
    assert out["accepted"] is False
    assert out["reject_reason"] == "fee_adjusted_negative"
