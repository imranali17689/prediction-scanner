"""
Fetch phase: provider-agnostic fetch_all_markets + legacy per-provider helpers.
"""
import time
from typing import Any

from domain.statuses import Provider
from connectors.gamma import get_markets, extract_clob_token_ids
from connectors.kalshi import get_open_markets_paginated, filter_kalshi_markets_for_poly_overlap


def kalshi_market_question(market: dict) -> str:
    """
    Kalshi text used for matching: combine title + subtitle + rules_primary
    when rules_primary is present.
    """
    title = (market.get("title") or "").strip()
    rules = (market.get("rules_primary") or "").strip()
    subtitle = (market.get("subtitle") or "").strip()
    if rules:
        return f"{title} {subtitle} {rules}".strip()
    return f"{title} {subtitle}".strip()


def fetch_polymarket(*, limit: int = 1000) -> dict:
    """
    Fetch Polymarket markets from Gamma and extract token IDs.
    Returns dict: poly_markets, polymarket_token_ids, time_to_fetch_poly, total_poly_markets_collected.
    """
    t0 = time.time()
    poly_markets = get_markets(limit=limit)
    time_to_fetch_poly = time.time() - t0
    polymarket_token_ids = extract_clob_token_ids(poly_markets, yes_only=False)
    return {
        "poly_markets": poly_markets,
        "polymarket_token_ids": polymarket_token_ids,
        "time_to_fetch_poly": time_to_fetch_poly,
        "total_poly_markets_collected": len(poly_markets),
    }


def fetch_kalshi(
    *,
    max_markets: int = 50,
    disable_poly_overlap_filter: bool = True,
) -> dict:
    """
    Fetch open Kalshi markets and optionally filter by poly overlap.
    Returns dict: raw_kalshi_list, kalshi_markets, time_to_fetch_kalshi, total_kalshi_markets_collected.
    """
    t0 = time.time()
    raw_kalshi_list = get_open_markets_paginated(max_markets=max_markets)
    kalshi_markets = []
    for m in raw_kalshi_list:
        ob_id = (m.get("market_ticker") or m.get("ticker") or "").strip()
        event_title = (m.get("event_title") or m.get("event_ticker") or "").strip()
        question_text = kalshi_market_question(m)
        kalshi_raw_title = (m.get("title") or "").strip()
        kalshi_markets.append({
            "event_title": event_title,
            "title": question_text,
            "raw_title": kalshi_raw_title,
            "ticker": ob_id,
            "market_ticker": m.get("market_ticker"),
        })
    time_to_fetch_kalshi = time.time() - t0
    total_kalshi_markets_collected = len(kalshi_markets)

    filter_stats = {}
    if not disable_poly_overlap_filter:
        before_filter_count = len(kalshi_markets)
        filtered_markets = filter_kalshi_markets_for_poly_overlap(kalshi_markets)
        after_filter_count = len(filtered_markets)
        if after_filter_count == 0:
            filter_stats = {"before_filter_count": before_filter_count, "after_filter_count": 0, "fallback_used": 1}
        else:
            kalshi_markets = filtered_markets
            filter_stats = {"before_filter_count": before_filter_count, "after_filter_count": after_filter_count, "fallback_used": 0}

    return {
        "raw_kalshi_list": raw_kalshi_list,
        "kalshi_markets": kalshi_markets,
        "time_to_fetch_kalshi": time_to_fetch_kalshi,
        "total_kalshi_markets_collected": total_kalshi_markets_collected,
        "filter_stats": filter_stats,
    }


def fetch_all_markets(
    clients: list[Any],
    limits_by_provider: dict[Provider, int],
    *,
    disable_poly_overlap_filter: bool = True,
) -> dict:
    """
    Fetch markets from each ProviderClient. Returns structure compatible with run_once prints.
    keys: markets_by_provider, time_by_provider, polymarket_token_ids, raw_kalshi_list,
    filter_stats, total_poly_markets_collected, total_kalshi_markets_collected, time_to_fetch_poly, time_to_fetch_kalshi,
    poly_markets, kalshi_markets (list of raw dicts for match/evaluate).
    """
    from domain.models import Market
    markets_by_provider: dict[Provider, list] = {}
    time_by_provider: dict[Provider, float] = {}
    raw_kalshi_list: list[dict] = []
    filter_stats: dict = {}
    kalshi_client: Any = None

    for client in clients:
        limit = limits_by_provider.get(client.provider, 0)
        if limit <= 0:
            continue
        t0 = time.time()
        markets = client.fetch_markets(limit)
        time_by_provider[client.provider] = time.time() - t0
        markets_by_provider[client.provider] = markets
        if client.provider == Provider.KALSHI and hasattr(client, "last_raw_kalshi_list"):
            raw_kalshi_list = getattr(client, "last_raw_kalshi_list", [])
            kalshi_client = client

    if kalshi_client is not None and not disable_poly_overlap_filter and Provider.KALSHI in markets_by_provider:
        before = len(markets_by_provider[Provider.KALSHI])
        filtered = kalshi_client.apply_poly_overlap_filter(markets_by_provider[Provider.KALSHI])
        after = len(filtered)
        if after == 0:
            filter_stats = {"before_filter_count": before, "after_filter_count": 0, "fallback_used": 1}
        else:
            markets_by_provider[Provider.KALSHI] = filtered
            filter_stats = {"before_filter_count": before, "after_filter_count": after, "fallback_used": 0}

    poly_markets_raw = [m.raw for m in markets_by_provider.get(Provider.POLY, [])]
    kalshi_markets_raw = [m.raw for m in markets_by_provider.get(Provider.KALSHI, [])]
    polymarket_token_ids = extract_clob_token_ids(poly_markets_raw, yes_only=False) if poly_markets_raw else []

    return {
        "markets_by_provider": markets_by_provider,
        "time_by_provider": time_by_provider,
        "poly_markets": poly_markets_raw,
        "kalshi_markets": kalshi_markets_raw,
        "polymarket_token_ids": polymarket_token_ids,
        "raw_kalshi_list": raw_kalshi_list,
        "filter_stats": filter_stats,
        "total_poly_markets_collected": len(poly_markets_raw),
        "total_kalshi_markets_collected": len(kalshi_markets_raw),
        "time_to_fetch_poly": time_by_provider.get(Provider.POLY, 0.0),
        "time_to_fetch_kalshi": time_by_provider.get(Provider.KALSHI, 0.0),
    }
