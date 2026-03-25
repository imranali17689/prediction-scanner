"""
Kalshi ProviderClient adapter using kalshi.py.
"""
import logging
import re
from collections import Counter
from typing import Any

from app.logging import get_logger
from domain.models import Market, QuoteDict
from domain.statuses import Provider, map_provider_status

from connectors.kalshi import (
    get_open_markets_paginated,
    get_markets_page,
    fetch_kalshi_orderbook,
    get_kalshi_best_quotes,
    filter_kalshi_markets_for_poly_overlap,
)

_log = get_logger(__name__)


def is_kalshi_junk(market: dict[str, Any]) -> tuple[bool, str]:
    """
    Classify market as junk (non-comparable) or keep. Returns (True, reason_str) if junk, (False, "") if keep.
    """
    ticker = (market.get("ticker") or "").upper()
    title = (market.get("title") or "").lower()

    if "CROSSCATEGORY" in ticker:
        return (True, "CROSSCATEGORY")
    if "SPORTSMULTIGAME" in ticker:
        return (True, "SPORTSMULTIGAME")
    if title.strip().startswith("yes "):
        return (True, "title_starts_yes")
    if "points scored" in title:
        return (True, "points_scored")
    if re.search(r"\b\d+\+\b", title):
        return (True, "digit_plus")
    parts = [p.strip() for p in title.split(",") if p.strip()]
    yes_clauses = sum(1 for p in parts if p.startswith("yes "))
    if yes_clauses >= 2:
        return (True, "multi_yes_clauses")
    return (False, "")


def is_valid_kalshi_market(market: dict[str, Any]) -> bool:
    """True if market is not junk (convenience wrapper around is_kalshi_junk)."""
    junk, _ = is_kalshi_junk(market)
    return not junk


def _kalshi_market_question(m: dict[str, Any]) -> str:
    """Build question text from title/subtitle/rules. Missing rules_primary is non-fatal (use empty string)."""
    title = (m.get("title") or "").strip()
    rules = (m.get("rules_primary") or "").strip()
    subtitle = (m.get("subtitle") or "").strip()
    if rules:
        return f"{title} {subtitle} {rules}".strip()
    return f"{title} {subtitle}".strip()


def _raw_to_market_dict(m: dict[str, Any]) -> dict[str, Any]:
    """Build the standard market dict (ticker, title, etc.) from raw API market."""
    ob_id = (m.get("market_ticker") or m.get("ticker") or "").strip()
    event_title = (m.get("event_title") or m.get("event_ticker") or "").strip()
    question_text = _kalshi_market_question(m)
    kalshi_raw_title = (m.get("title") or "").strip()
    return {
        "event_title": event_title,
        "title": question_text,
        "raw_title": kalshi_raw_title,
        "ticker": ob_id,
        "market_ticker": m.get("market_ticker"),
    }


def fetch_kalshi_markets_filtered(
    target_kept: int = 300,
    max_raw: int = 25000,
    page_limit: int = 100,
    disable_junk_filter: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Paginate /markets?limit=&status=open&cursor=, filter with is_kalshi_junk (unless disabled), stop when
    len(kept) >= target_kept or raw_seen >= max_raw. Returns (kept_market_dicts, all_raw_seen).
    When disable_junk_filter=True, all markets are kept but reject_counts are still populated for logging.
    """
    kept: list[dict[str, Any]] = []
    kept_raws: list[dict[str, Any]] = []  # raw API dict per kept market, for DEBUG
    all_raw: list[dict[str, Any]] = []
    reject_counts: Counter = Counter()
    cursor: str | None = None
    raw_seen = 0

    stop_at_kept = target_kept if not disable_junk_filter else max_raw + 1
    while raw_seen < max_raw and len(kept) < stop_at_kept:
        page = get_markets_page(limit=page_limit, cursor=cursor)
        markets = page.get("markets", [])
        if not markets:
            break
        for m in markets:
            raw_seen += 1
            all_raw.append(m)
            built = _raw_to_market_dict(m)
            junk, reason = is_kalshi_junk(built)
            if junk:
                reject_counts[reason] += 1
            if disable_junk_filter or not junk:
                kept.append(built)
                kept_raws.append(m)
                if not disable_junk_filter and len(kept) >= target_kept:
                    break
        if (not disable_junk_filter and len(kept) >= target_kept) or raw_seen >= max_raw:
            break
        cursor = page.get("cursor")
        if not cursor or len(markets) < page_limit:
            break

    total_rejected = sum(reject_counts.values())
    _log.info(
        "[KALSHI FILTER REASONS] total_raw=%s total_kept=%s total_rejected=%s reject_counts=%s",
        raw_seen,
        len(kept),
        total_rejected,
        dict(reject_counts),
    )
    if _log.isEnabledFor(logging.DEBUG):
        for i, (km, raw) in enumerate(zip(kept[:20], kept_raws[:20]), start=1):
            category = raw.get("category") or raw.get("subcategory") or raw.get("event_ticker") or "—"
            _log.debug(
                "Kalshi kept %s: ticker=%s title=%s category=%s",
                i,
                km.get("ticker") or "—",
                (km.get("title") or "—")[:80],
                category,
            )

    return (kept, all_raw)


class KalshiClient:
    """ProviderClient for Kalshi."""

    provider = Provider.KALSHI

    def __init__(
        self,
        *,
        disable_poly_overlap_filter: bool = True,
        disable_kalshi_junk_filter: bool = False,
    ):
        self.disable_poly_overlap_filter = disable_poly_overlap_filter
        self.disable_kalshi_junk_filter = disable_kalshi_junk_filter
        self._last_raw_kalshi_list: list[dict] = []

    def fetch_markets(self, limit: int) -> list[Market]:
        kept, all_raw = fetch_kalshi_markets_filtered(
            target_kept=limit,
            max_raw=25000,
            page_limit=100,
            disable_junk_filter=self.disable_kalshi_junk_filter,
        )
        self._last_raw_kalshi_list = all_raw
        return [Market(raw=km) for km in kept]

    def apply_poly_overlap_filter(self, kalshi_markets: list[Market]) -> list[Market]:
        """Optionally filter Kalshi markets by poly overlap. Returns filtered list or original if filter yields 0."""
        if self.disable_poly_overlap_filter:
            return kalshi_markets
        raw_list = [m.raw for m in kalshi_markets]
        filtered = filter_kalshi_markets_for_poly_overlap(raw_list)
        if not filtered:
            return kalshi_markets
        return [Market(raw=f) for f in filtered]

    @property
    def last_raw_kalshi_list(self) -> list[dict]:
        return self._last_raw_kalshi_list

    def fetch_quote(self, market: Market) -> tuple[QuoteDict | None, dict]:
        raw = market.raw
        ticker = (raw.get("market_ticker") or raw.get("ticker") or "").strip()
        out_status: dict = {}
        if not ticker:
            out_status["status"] = "kalshi_empty_ticker"
            out_status["url"] = "n/a"
            out_status["status_code"] = None
            return (None, out_status)
        kalshi_ob = fetch_kalshi_orderbook(ticker, out_status, verbose=False)
        if kalshi_ob is None:
            out_status.setdefault("status", "kalshi_fetch_failed")
            return (None, out_status)
        kq = get_kalshi_best_quotes(kalshi_ob)
        if kq is None:
            out_status.setdefault("status", "kalshi_fetch_failed")
            return (None, out_status)
        liquidity_status = kq.get("liquidity_status")
        liquidity_detail = kq.get("liquidity_detail")
        if liquidity_status:
            out_status["liquidity_status"] = liquidity_status
            out_status["liquidity_detail"] = liquidity_detail or ""
        _log.info(
            "[KALSHI BOOK PARSED] ticker=%s yes_bid=%s yes_ask=%s no_bid=%s no_ask=%s liquidity_status=%s liquidity_detail=%s",
            ticker,
            kq.get("yes_bid"),
            kq.get("yes_ask"),
            kq.get("no_bid"),
            kq.get("no_ask"),
            liquidity_status or "liquid",
            liquidity_detail or "",
        )
        return (kq, out_status)
