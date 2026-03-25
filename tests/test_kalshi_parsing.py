"""
Unit tests for Kalshi orderbook parsing. One-sided books must parse successfully
and return Quote-like dict with None for missing sides (no exception, no fetch_failed).
Offline; no network.
"""
import pytest

from connectors.kalshi import (
    parse_kalshi_orderbook_structured,
    get_kalshi_best_quotes,
)


def test_one_sided_bids_yes_only_returns_yes_ask_none():
    """Minimal payload: only bids_yes present, no asks_yes. Parser must succeed with yes_ask=None."""
    # Kalshi API shape: orderbook.yes = list of [price_cents, size] (bids only)
    payload = {
        "orderbook": {
            "yes": [[10, 100]],   # 10 cents = 0.10, size 100
            "no": [],
        }
    }
    result = parse_kalshi_orderbook_structured(payload)
    assert result is not None
    assert result["yes_bid"] == 0.10
    assert result["yes_ask"] is None
    assert result["no_bid"] is None
    assert result.get("raw") is payload


def test_one_sided_get_kalshi_best_quotes_returns_dict_not_none():
    """One-sided book (only yes_bid) must yield a quote dict from get_kalshi_best_quotes, not None."""
    structured = {
        "yes_bid": 0.10,
        "yes_ask": None,
        "no_bid": None,
        "no_ask": None,
        "raw": {"orderbook": {"yes": [[10, 100]], "no": []}},
    }
    q = get_kalshi_best_quotes(structured)
    assert q is not None
    assert q["yes_bid"] == 0.10
    assert q["yes_ask"] is None
    assert q.get("yes_mid") is not None  # can use yes_bid as mid when ask missing
    assert q.get("liquidity_status") == "illiquid"
    assert q.get("liquidity_detail") == "one_sided_orderbook"
    assert q.get("source") == "kalshi"


def test_one_sided_dict_yes_bids_only():
    """API returns yes as dict with only 'bids' (no 'asks'). Parser returns yes_ask=None."""
    payload = {
        "orderbook": {
            "yes": {"bids": [[15, 200]], "asks": []},
            "no": {},
        }
    }
    result = parse_kalshi_orderbook_structured(payload)
    assert result is not None
    assert result["yes_bid"] == 0.15
    assert result["yes_ask"] is None


def test_one_sided_fixture_produces_illiquid_and_rejects():
    """One-sided Kalshi book (missing asks) -> liquidity_status=illiquid, evaluation rejects with reason=illiquid, detail=one_sided_orderbook."""
    # Fixture: Kalshi orderbook with only yes bids, no asks (one-sided)
    fixture = {
        "orderbook": {
            "yes": [[50, 100]],
            "no": [],
        }
    }
    from connectors.kalshi import parse_kalshi_orderbook_structured
    parsed = parse_kalshi_orderbook_structured(fixture)
    assert parsed["yes_bid"] == 0.50
    assert parsed["yes_ask"] is None
    assert parsed["no_bid"] is None
    assert parsed["no_ask"] is None
    parsed["raw"] = fixture
    q = get_kalshi_best_quotes(parsed)
    assert q is not None
    assert q.get("liquidity_status") == "illiquid"
    assert q.get("liquidity_detail") == "one_sided_orderbook"
    from pipeline.evaluate import _debug_opp_decision
    decision = _debug_opp_decision(
        poly_bid=0.48,
        poly_ask=0.52,
        poly_mid=0.50,
        poly_liq=100.0,
        kalshi_q=q,
        threshold=-1.0,
        synthetic=False,
        opp_min_liquidity=50.0,
        max_spread_pct=0.20,
    )
    assert decision["accepted"] is False
    assert decision.get("reject_reason") == "illiquid"
    assert "one_sided_orderbook" in (decision.get("reject_detail") or "")
