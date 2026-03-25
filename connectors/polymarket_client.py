"""
Polymarket ProviderClient adapter using gamma + polymarket CLOB.
"""
import json
from typing import Any

from app.logging import get_logger
from domain.models import Market, QuoteDict
from domain.statuses import Provider

from connectors.gamma import get_markets, extract_clob_token_ids
from connectors.polymarket import get_orderbook as poly_orderbook
from utils.normalize import polymarket_best_bid_ask

_log = get_logger(__name__)


def _poly_token_id(raw: dict[str, Any]) -> str | None:
    clob = raw.get("clobTokenIds")
    if isinstance(clob, str) and clob.strip():
        try:
            clob = json.loads(clob)
        except Exception:
            return None
    if not isinstance(clob, list) or len(clob) < 1:
        return None
    return str(clob[0])


def get_polymarket_best_quotes(book: dict, market_id: str | None = None) -> QuoteDict:
    """
    Parse Polymarket CLOB book into canonical QuoteDict.
    Single-token book: yes_bid/yes_ask from bids/asks; no_bid/no_ask are None.
    If any of the four sides we expose is missing (for this token, yes_bid or yes_ask), set
    liquidity_status="illiquid", liquidity_detail="missing_side".
    """
    bid, ask, _bid_sz, _ask_sz = polymarket_best_bid_ask(book)
    yes_bid = bid
    yes_ask = ask
    no_bid = None
    no_ask = None
    # Poly single-token: we only have yes side; missing means yes_bid or yes_ask absent
    missing = yes_bid is None or yes_ask is None
    out: QuoteDict = {
        "yes_bid": yes_bid,
        "yes_ask": yes_ask,
        "no_bid": no_bid,
        "no_ask": no_ask,
        "source": "polymarket",
        "raw": book,
    }
    if missing:
        out["liquidity_status"] = "illiquid"
        out["liquidity_detail"] = "missing_side"
    return out


class PolymarketClient:
    """ProviderClient for Polymarket (Gamma markets + CLOB orderbook)."""

    provider = Provider.POLY

    def fetch_markets(self, limit: int) -> list[Market]:
        raw_list = get_markets(limit=limit)
        return [Market(raw=m) for m in raw_list]

    def fetch_quote(self, market: Market) -> tuple[QuoteDict | None, dict]:
        raw = market.raw
        token_id = _poly_token_id(raw)
        if not token_id:
            return (None, {"status": "poly_no_token"})
        try:
            book = poly_orderbook(token_id)
        except Exception:
            return (None, {"status": "poly_fetch_failed"})
        if not book:
            return (None, {"status": "poly_fetch_failed"})
        q = get_polymarket_best_quotes(book, market_id=token_id)
        _log.info(
            "[POLY BOOK PARSED] market_id=%s yes_bid=%s yes_ask=%s no_bid=%s no_ask=%s liquidity_status=%s liquidity_detail=%s",
            token_id,
            q.get("yes_bid"),
            q.get("yes_ask"),
            q.get("no_bid"),
            q.get("no_ask"),
            q.get("liquidity_status", "liquid"),
            q.get("liquidity_detail", ""),
        )
        return (q, {"status": "ok"})
