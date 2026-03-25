"""
Unit tests for Polymarket orderbook parsing and QuoteDict shape.
Missing side (e.g. only yes bids) must yield liquidity_status=illiquid, liquidity_detail=missing_side.
Offline; no network.
"""
import pytest

from connectors.polymarket_client import get_polymarket_best_quotes


def test_missing_side_only_yes_bids_returns_illiquid():
    """Poly book with only bids (no asks) -> QuoteDict has liquidity_status=illiquid, liquidity_detail=missing_side, source=polymarket."""
    book = {
        "bids": [[0.55, 100.0]],
        "asks": [],
    }
    q = get_polymarket_best_quotes(book)
    assert isinstance(q, dict)
    assert q.get("yes_bid") == 0.55
    assert q.get("yes_ask") is None
    assert q.get("no_bid") is None
    assert q.get("no_ask") is None
    assert q.get("source") == "polymarket"
    assert q.get("liquidity_status") == "illiquid"
    assert q.get("liquidity_detail") == "missing_side"
    assert q.get("raw") is book


def test_missing_side_only_yes_asks_returns_illiquid():
    """Poly book with only asks (no bids) -> illiquid, missing_side."""
    book = {
        "bids": [],
        "asks": [[0.60, 50.0]],
    }
    q = get_polymarket_best_quotes(book)
    assert q.get("yes_bid") is None
    assert q.get("yes_ask") == 0.60
    assert q.get("source") == "polymarket"
    assert q.get("liquidity_status") == "illiquid"
    assert q.get("liquidity_detail") == "missing_side"


def test_two_sided_returns_liquid():
    """Poly book with both bids and asks -> no liquidity_status or liquid."""
    book = {
        "bids": [[0.48, 100.0]],
        "asks": [[0.52, 80.0]],
    }
    q = get_polymarket_best_quotes(book)
    assert q.get("yes_bid") == 0.48
    assert q.get("yes_ask") == 0.52
    assert q.get("source") == "polymarket"
    assert q.get("liquidity_status", "liquid") != "illiquid"
    assert "missing_side" not in (q.get("liquidity_detail") or "")


def test_illiquid_poly_quote_rejected_in_decision_flow():
    """When poly_quote is illiquid, _debug_opp_decision rejects with reject_reason=illiquid.
    Provider is carried by the quote; evaluation uses quote.source for provider."""
    from pipeline.evaluate import _debug_opp_decision

    # Simulate illiquid poly: we pass poly_bid=None, poly_ask=None so decision rejects as illiquid
    illiquid_poly_quote = {
        "yes_bid": None,
        "yes_ask": 0.50,
        "no_bid": None,
        "no_ask": None,
        "source": "polymarket",
        "liquidity_status": "illiquid",
        "liquidity_detail": "missing_side",
    }
    # _debug_opp_decision takes poly_bid, poly_ask (from poly_quote), kalshi_q
    decision = _debug_opp_decision(
        poly_bid=illiquid_poly_quote.get("yes_bid"),
        poly_ask=illiquid_poly_quote.get("yes_ask"),
        poly_mid=0.50,
        poly_liq=100.0,
        kalshi_q={"yes_bid": 0.48, "yes_ask": 0.52},
        threshold=-1.0,
        synthetic=False,
        question="Test?",
        opp_min_liquidity=50.0,
        max_spread_pct=0.20,
    )
    assert decision["accepted"] is False
    assert decision.get("reject_reason") == "illiquid"
    assert "missing_side" in (decision.get("reject_detail") or "")


def test_evaluate_rejects_illiquid_poly_quote_with_provider_polymarket():
    """Integration-style: evaluate_candidates with mock Poly returning illiquid QuoteDict
    produces a rejected_record with reason=illiquid and provider=polymarket."""
    from domain.statuses import Provider
    from pipeline.evaluate import evaluate_candidates

    illiquid_poly_quote = {
        "yes_bid": 0.48,
        "yes_ask": None,
        "no_bid": None,
        "no_ask": None,
        "source": "polymarket",
        "raw": {"bids": [[0.48, 100]], "asks": []},
        "liquidity_status": "illiquid",
        "liquidity_detail": "missing_side",
    }
    valid_kalshi_quote = {
        "yes_bid": 0.46,
        "yes_ask": 0.50,
        "no_bid": 0.50,
        "no_ask": 0.54,
        "yes_mid": 0.48,
        "source": "kalshi",
        "raw": {"orderbook": {"yes": [[46, 100], [50, 100]], "no": [[50, 100], [54, 100]]}},
    }

    class MockPolyClient:
        provider = Provider.POLY

        def fetch_markets(self, limit: int):
            return []

        def fetch_quote(self, market):
            return (illiquid_poly_quote, {"status": "ok"})

    class MockKalshiClient:
        provider = Provider.KALSHI

        def fetch_markets(self, limit: int):
            return []

        def fetch_quote(self, market):
            return (valid_kalshi_quote, {"status": "ok"})

    matches = [
        {
            "poly_market": {"question": "Will X?", "title": "Will X?", "clobTokenIds": '["token-a"]'},
            "kalshi_market": {"ticker": "KX", "title": "Will X?", "market_ticker": "KX"},
            "poly_question": "Will X?",
            "kalshi_question": "Will X?",
            "match_score": 0.9,
        }
    ]
    clients = {Provider.POLY: MockPolyClient(), Provider.KALSHI: MockKalshiClient()}
    result = evaluate_candidates(
        matches,
        [],
        [],
        clients_by_provider=clients,
        max_edge_candidates=5,
    )
    rejected = result["rejected_records"]
    assert len(rejected) >= 1
    illiquid_rejects = [r for r in rejected if r.get("reason") == "illiquid" and r.get("provider") == "polymarket"]
    assert len(illiquid_rejects) >= 1, "Expected at least one reject with reason=illiquid and provider=polymarket"
    assert illiquid_rejects[0].get("detail") == "missing_side"
