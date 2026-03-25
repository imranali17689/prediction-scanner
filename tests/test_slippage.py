"""
Unit tests for engine.slippage: vwap_fill, effective_yes_buy_price, effective_yes_sell_price.
Offline and deterministic.
"""
import pytest

from engine.slippage import (
    vwap_fill,
    effective_yes_buy_price,
    effective_yes_sell_price,
)


def test_vwap_fill_exact_single_level():
    """Single level fills exactly: (0.50, 100) at target 100 -> (0.50, 100)."""
    levels = [(0.50, 100.0)]
    out = vwap_fill(levels, 100.0)
    assert out is not None
    vwap, filled = out
    assert vwap == 0.50
    assert filled == 100.0


def test_vwap_fill_multi_level():
    """Multi-level: (0.50, 30), (0.52, 70) for target 100 -> VWAP = 0.50*30 + 0.52*70 = 51.4/100 = 0.514."""
    levels = [(0.50, 30.0), (0.52, 70.0)]
    out = vwap_fill(levels, 100.0)
    assert out is not None
    vwap, filled = out
    assert abs(vwap - 0.514) < 1e-5
    assert filled == 100.0


def test_vwap_fill_insufficient_depth_returns_none():
    """Total depth < target_size -> None."""
    levels = [(0.50, 30.0), (0.52, 40.0)]  # total 70
    out = vwap_fill(levels, 100.0)
    assert out is None


def test_vwap_fill_empty_levels_returns_none():
    """Empty levels -> None."""
    assert vwap_fill([], 10.0) is None


def test_vwap_fill_zero_target_returns_none():
    """target_size <= 0 -> None."""
    assert vwap_fill([(0.50, 100.0)], 0.0) is None
    assert vwap_fill([(0.50, 100.0)], -1.0) is None


def test_effective_yes_buy_price_uses_asks():
    """effective_yes_buy_price uses yes_asks_levels (lift asks)."""
    orderbook = {
        "yes_asks_levels": [(0.52, 50.0), (0.54, 50.0)],
        "yes_bids_levels": [(0.48, 100.0)],
    }
    p = effective_yes_buy_price(orderbook, 100.0)
    assert p is not None
    assert abs(p - 0.53) < 1e-5  # (0.52*50 + 0.54*50)/100


def test_effective_yes_sell_price_uses_bids():
    """effective_yes_sell_price uses yes_bids_levels (hit bids)."""
    orderbook = {
        "yes_bids_levels": [(0.50, 40.0), (0.48, 60.0)],
        "yes_asks_levels": [(0.52, 100.0)],
    }
    p = effective_yes_sell_price(orderbook, 100.0)
    assert p is not None
    assert abs(p - (0.50 * 40 + 0.48 * 60) / 100.0) < 1e-5


def test_effective_yes_buy_missing_levels_returns_none():
    """Missing yes_asks_levels -> None."""
    assert effective_yes_buy_price({}, 10.0) is None
    assert effective_yes_buy_price({"yes_bids_levels": [(0.5, 100)]}, 10.0) is None


def test_effective_yes_sell_insufficient_depth_returns_none():
    """Insufficient depth in bids -> None."""
    orderbook = {"yes_bids_levels": [(0.50, 20.0)]}
    assert effective_yes_sell_price(orderbook, 50.0) is None


# --- Integration: _apply_effective_prices with synthetic orderbooks ---


def test_apply_effective_best_edge_positive_effective_negative_rejects():
    """Top-of-book edge positive but effective edge negative (slippage) -> reject."""
    from pipeline.evaluate import _debug_opp_decision, _apply_effective_prices

    # Top of book: poly 0.50/0.52, kalshi 0.54/0.55 -> BUY_POLY path = 0.54 - 0.52 = 0.02 (best), fee_adj = 0.02 - 0.02 = 0 -> accepted
    kalshi_q = {"yes_bid": 0.54, "yes_ask": 0.55}
    decision = _debug_opp_decision(
        poly_bid=0.50, poly_ask=0.52, poly_mid=0.51, poly_liq=100.0,
        kalshi_q=kalshi_q, threshold=-0.02, synthetic=False,
        opp_min_liquidity=50.0, max_spread_pct=0.20,
    )
    assert decision["best_path"] == "BUY_POLY_YES_SELL_KALSHI_YES"
    assert decision["accepted"] is True

    # Depth at 50: poly buy VWAP (0.52*10+0.56*40)/50 = 0.552; kalshi sell VWAP (0.54*10+0.48*40)/50 = 0.492. edge_effective = 0.492 - 0.552 = -0.06 -> reject
    poly_book = {"bids": [[0.50, 100]], "asks": [[0.52, 10], [0.56, 40]]}
    kalshi_ob = {"yes_bids_levels": [(0.54, 10), (0.48, 40)], "yes_asks_levels": [(0.55, 100)]}
    _apply_effective_prices(decision, poly_book, kalshi_ob, [50.0], 10000, -0.02, 0.01)  # allow high slippage so candidate is considered
    assert decision.get("depth_ok") is True
    assert decision.get("edge_effective") is not None
    assert decision["edge_effective"] < -0.02
    assert decision["accepted"] is False
    assert decision["reject_reason"] in ("edge_below_threshold", "fee_adjusted_negative")


def test_apply_effective_chooses_best_trade_size():
    """Among trade_sizes, the one with best fee-adjusted effective edge is selected."""
    from pipeline.evaluate import _debug_opp_decision, _apply_effective_prices

    kalshi_q = {"yes_bid": 0.48, "yes_ask": 0.52}  # SELL_POLY path: poly_bid - kalshi_ask = 0.50 - 0.52 = -0.02; BUY_POLY: 0.48 - 0.52 = -0.04. Best = SELL_POLY -0.02
    decision = _debug_opp_decision(
        poly_bid=0.50, poly_ask=0.54, poly_mid=0.52, poly_liq=100.0,
        kalshi_q=kalshi_q, threshold=-0.05, synthetic=False,
        opp_min_liquidity=50.0, max_spread_pct=0.20,
    )
    assert decision["best_path"] == "SELL_POLY_YES_BUY_KALSHI_YES"
    # Poly bids: 0.50 @ 20, 0.48 @ 80. Kalshi asks: 0.52 @ 30, 0.54 @ 70.
    # size 25: poly sell VWAP 0.50, kalshi buy VWAP 0.52 -> edge = 0.50 - 0.52 = -0.02
    # size 100: poly sell VWAP (0.50*20+0.48*80)/100 = 0.484, kalshi buy VWAP (0.52*30+0.54*70)/100 = 0.534 -> edge = 0.484 - 0.534 = -0.05
    # So size 25 has better effective edge. Select trade_sizes [25, 100]; should pick 25.
    poly_book = {"bids": [[0.50, 20], [0.48, 80]], "asks": [[0.54, 100]]}
    kalshi_ob = {"yes_bids_levels": [(0.48, 100)], "yes_asks_levels": [(0.52, 30), [0.54, 70]]}
    _apply_effective_prices(decision, poly_book, kalshi_ob, [25.0, 100.0], 500, -0.05, 0.01)
    assert decision.get("depth_ok") is True
    assert decision.get("trade_size") == 25.0
    assert decision.get("edge_effective") is not None
    assert decision["edge_effective"] > -0.05
