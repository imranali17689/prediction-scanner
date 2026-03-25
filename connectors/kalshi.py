"""
Kalshi API client: rate-limited HTTP, TTL caches per endpoint, retries with backoff.
"""
import logging
import random
import time
import requests
from collections import deque
from typing import Any, Optional

from app.logging import get_logger
from utils.cache import TTLCache

logger = get_logger(__name__)

BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"
_SESSION = requests.Session()

# Per-endpoint TTL caches (cache key = endpoint + params)
_CACHE_EVENTS = TTLCache(ttl_seconds=30, max_items=64)
_CACHE_MARKETS = TTLCache(ttl_seconds=60, max_items=512)
_CACHE_ORDERBOOK = TTLCache(ttl_seconds=5, max_items=1024)

# Rate limiter: max 3 requests per second globally
_RATE_LIMIT_MAX_PER_SEC = 3
_request_times: deque[float] = deque()


def _rate_limit_wait() -> None:
    """Sleep if we've hit 3 req/sec so we stay under the limit."""
    now = time.time()
    while _request_times and _request_times[0] < now - 1.0:
        _request_times.popleft()
    while len(_request_times) >= _RATE_LIMIT_MAX_PER_SEC:
        sleep_until = _request_times[0] + 1.0 - now
        if sleep_until > 0:
            time.sleep(sleep_until)
        now = time.time()
        if _request_times and _request_times[0] < now - 1.0:
            _request_times.popleft()
    _request_times.append(time.time())


def _kalshi_get_json(
    url: str,
    headers: Optional[dict] = None,
    params: Optional[dict] = None,
    cache_key: Optional[str] = None,
    cache: Optional[TTLCache] = None,
    cache_ttl: Optional[float] = None,
    max_retries: int = 5,
    base_delay: float = 0.5,
    timeout: int = 15,
    out_error: Optional[dict] = None,
) -> dict:
    """GET JSON with rate limit, optional cache, and retries on 429/5xx. On failure, fills out_error with url, status_code, response_snippet, exception_type if provided."""
    if cache_key and cache is not None:
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

    backoff = base_delay
    last_exc: Optional[Exception] = None
    last_r: Optional[requests.Response] = None
    for attempt in range(max_retries):
        _rate_limit_wait()
        try:
            r = _SESSION.get(url, headers=headers or {}, params=params, timeout=timeout)
            last_r = r
            if r.status_code == 429:
                wait = backoff
                ra = r.headers.get("Retry-After")
                if ra is not None:
                    try:
                        wait = min(float(ra), 30.0)
                    except ValueError:
                        pass
                wait = min(wait + random.uniform(0, 0.5), 30.0)
                time.sleep(wait)
                backoff = min(backoff * 2, 30.0)
                continue
            if 500 <= r.status_code < 600:
                wait = min(backoff + random.uniform(0, 0.5), 30.0)
                time.sleep(wait)
                backoff = min(backoff * 2, 30.0)
                continue
            r.raise_for_status()
            data = r.json()
            if cache_key and cache is not None:
                cache.set(cache_key, data, ttl_seconds=cache_ttl)
            return data
        except requests.RequestException as e:
            last_exc = e
            if hasattr(e, "response") and e.response is not None:
                last_r = e.response
            if attempt == max_retries - 1:
                if out_error is not None:
                    out_error["url"] = last_r.url if last_r is not None else url
                    out_error["status_code"] = last_r.status_code if last_r is not None else None
                    raw = (last_r.text[:200] if last_r is not None and last_r.text else "") or (str(last_exc)[:200] if last_exc else "")
                    out_error["response_snippet"] = raw
                    out_error["raw_text_snippet"] = raw
                    out_error["exception_type"] = type(last_exc).__name__ if last_exc else None
                    out_error["exception_message"] = str(last_exc)[:200] if last_exc else ""
                raise RuntimeError(f"Kalshi request failed after {max_retries} retries") from last_exc
            wait = min(backoff + random.uniform(0, 0.5), 30.0)
            time.sleep(wait)
            backoff = min(backoff * 2, 30.0)
    if out_error is not None and last_exc is not None:
        out_error["url"] = last_r.url if last_r is not None else url
        out_error["status_code"] = last_r.status_code if last_r is not None else None
        raw = (last_r.text[:200] if last_r is not None and last_r.text else "") or (str(last_exc)[:200] if last_exc else "")
        out_error["response_snippet"] = raw
        out_error["raw_text_snippet"] = raw
        out_error["exception_type"] = type(last_exc).__name__
        out_error["exception_message"] = str(last_exc)[:200] if last_exc else ""
    raise RuntimeError(f"Kalshi request failed after {max_retries} retries") from last_exc


# --- Orderbook parsing: YES/NO best bid; YES ask = 100 - NO bid, NO ask = 100 - YES bid (Kalshi is bid-only) ---
_missing_quotes_logged: set[str] = set()
_kalshi_debug_count = 0
KALSHI_DEBUG_MAX = 5

def reset_kalshi_debug_count() -> None:
    """Reset debug print counter (e.g. at start of each scan)."""
    global _kalshi_debug_count
    _kalshi_debug_count = 0


def _to_prob(value: Optional[float]) -> Optional[float]:
    """Ensure price is in 0-1 (convert cents if needed)."""
    if value is None:
        return None
    try:
        v = float(value)
        if v > 1.0:
            v = v / 100.0
        return max(0.0, min(1.0, v))
    except (TypeError, ValueError):
        return None


def _prices_cents_from_levels(levels: list) -> list[float]:
    """Extract price_in_cents from each level. Level format = [price_in_cents, size] or dict with 'price'."""
    if not levels:
        return []
    out: list[float] = []
    for lev in levels:
        if lev is None:
            continue
        if isinstance(lev, (list, tuple)) and len(lev) >= 1:
            try:
                out.append(float(lev[0]))
            except (TypeError, ValueError):
                pass
        elif isinstance(lev, dict):
            try:
                out.append(float(lev.get("price", 0)))
            except (TypeError, ValueError):
                pass
    return out


def _best_bid_cents(levels: list) -> Optional[float]:
    """Best bid = max(bids). Levels = [price_in_cents, size]."""
    prices = _prices_cents_from_levels(levels)
    return max(prices) if prices else None


def _best_ask_cents(levels: list) -> Optional[float]:
    """Best ask = min(asks) if asks exist. Levels = [price_in_cents, size]."""
    prices = _prices_cents_from_levels(levels)
    return min(prices) if prices else None


def _levels_from_side(side: Any) -> tuple[list, list]:
    """Return (bids_list, asks_list) from API side. side may be list (bids only) or dict with bids/asks."""
    if side is None:
        return [], []
    if isinstance(side, list):
        return (side, [])
    if isinstance(side, dict):
        bids = side.get("bids") or side.get("bid") or []
        asks = side.get("asks") or side.get("ask") or []
        if not isinstance(bids, list):
            bids = []
        if not isinstance(asks, list):
            asks = []
        return (bids, asks)
    return [], []


def _kalshi_levels_to_price_size(levels: list) -> list[tuple[float, float]]:
    """Convert Kalshi levels [price_cents, size] to list of (price 0-1, size)."""
    out: list[tuple[float, float]] = []
    for lev in levels or []:
        if lev is None:
            continue
        if isinstance(lev, (list, tuple)) and len(lev) >= 2:
            try:
                price_cents = float(lev[0])
                size = float(lev[1])
                if size <= 0:
                    continue
                out.append((price_cents / 100.0, size))
            except (TypeError, ValueError):
                pass
        elif isinstance(lev, dict):
            try:
                p = lev.get("price")
                s = lev.get("size") or lev.get("amount")
                if p is not None and s is not None:
                    price = float(p)
                    if price > 1.0:
                        price = price / 100.0
                    out.append((max(0.0, min(1.0, price)), float(s)))
            except (TypeError, ValueError):
                pass
    return out


def parse_kalshi_orderbook_structured(data: dict) -> dict[str, Any]:
    """
    Parse Kalshi orderbook API response into structured dict:
    yes_bid, yes_ask, no_bid, no_ask (float 0-1 or None), raw (original json).
    Accepts missing sides: empty bids_yes -> yes_bid=None, empty asks_yes -> yes_ask=None, etc.
    Always returns a structured dict; do NOT return None just because an ask side is missing.
    """
    out: dict[str, Any] = {
        "yes_bid": None,
        "yes_ask": None,
        "no_bid": None,
        "no_ask": None,
        "raw": data,
    }
    ob = data.get("orderbook") if isinstance(data, dict) else {}
    if not isinstance(ob, dict):
        ob = {}
    yes_raw = ob.get("yes")
    no_raw = ob.get("no")
    yes_bids, yes_asks = _levels_from_side(yes_raw)
    no_bids, no_asks = _levels_from_side(no_raw)

    # best_bid = max(bids), best_ask = min(asks) if asks exist else None. price = price_in_cents / 100.0
    yes_bid_c = _best_bid_cents(yes_bids) if yes_bids else _best_bid_cents(yes_raw if isinstance(yes_raw, list) else [])
    no_bid_c = _best_bid_cents(no_bids) if no_bids else _best_bid_cents(no_raw if isinstance(no_raw, list) else [])
    yes_ask_c = _best_ask_cents(yes_asks) if yes_asks else None
    no_ask_c = _best_ask_cents(no_asks) if no_asks else None

    if yes_bid_c is not None:
        out["yes_bid"] = _to_prob(yes_bid_c)
    if no_bid_c is not None:
        out["no_bid"] = _to_prob(no_bid_c)
    if yes_ask_c is not None:
        out["yes_ask"] = _to_prob(yes_ask_c)
    if no_ask_c is not None:
        out["no_ask"] = _to_prob(no_ask_c)
    # Do not synthesize missing sides; leave as None for deterministic illiquid classification
    # Depth for slippage: (price 0-1, size) sorted best-first. Bids desc, asks asc.
    yes_bids_ps = _kalshi_levels_to_price_size(yes_bids if yes_bids else (yes_raw if isinstance(yes_raw, list) else []))
    yes_asks_ps = _kalshi_levels_to_price_size(yes_asks)
    out["yes_bids_levels"] = sorted(yes_bids_ps, key=lambda x: -x[0]) if yes_bids_ps else []
    out["yes_asks_levels"] = sorted(yes_asks_ps, key=lambda x: x[0]) if yes_asks_ps else []
    return out


def get_kalshi_best_quotes(
    orderbook_json: dict,
    require_two_sided: bool = False,
) -> Optional[dict[str, Any]]:
    """
    Normalized quote: yes_bid, yes_ask, no_bid, no_ask (missing sides are None), source="kalshi", raw.
    Does NOT synthesize missing sides. If exactly one side exists for YES or NO, returns quote with
    liquidity_status="illiquid", liquidity_detail="one_sided_orderbook".
    require_two_sided: if True, return None unless all four sides present.
    """
    import os
    ob: dict = {}
    if "raw" in orderbook_json and ("yes_bid" in orderbook_json or "no_bid" in orderbook_json):
        yes_bid = orderbook_json.get("yes_bid")
        yes_ask = orderbook_json.get("yes_ask")
        no_bid = orderbook_json.get("no_bid")
        no_ask = orderbook_json.get("no_ask")
        ob = (orderbook_json.get("raw") or {}).get("orderbook") or {}
    else:
        ob = orderbook_json.get("orderbook") or {}
        yes_raw = ob.get("yes") or []
        no_raw = ob.get("no") or []
        yes_bids, yes_asks = _levels_from_side(yes_raw)
        no_bids, no_asks = _levels_from_side(no_raw)
        yes_bid_c = _best_bid_cents(yes_bids) if yes_bids else _best_bid_cents(yes_raw if isinstance(yes_raw, list) else [])
        no_bid_c = _best_bid_cents(no_bids) if no_bids else _best_bid_cents(no_raw if isinstance(no_raw, list) else [])
        yes_ask_c = _best_ask_cents(yes_asks)
        no_ask_c = _best_ask_cents(no_asks)
        yes_bid = _to_prob(yes_bid_c) if yes_bid_c is not None else None
        no_bid = _to_prob(no_bid_c) if no_bid_c is not None else None
        yes_ask = _to_prob(yes_ask_c) if yes_ask_c is not None else None
        no_ask = _to_prob(no_ask_c) if no_ask_c is not None else None

    source_list: list[str] = []
    if yes_bid is not None or yes_ask is not None:
        source_list.append("yes_orderbook")
    if no_bid is not None or no_ask is not None:
        source_list.append("no_orderbook")

    def _mid(bid: Optional[float], ask: Optional[float], fallback_name: str) -> Optional[float]:
        if bid is not None and ask is not None:
            return (bid + ask) / 2.0
        if bid is not None:
            return bid
        if ask is not None:
            return ask
        for key in ("last_price", "mark_price", "midpoint"):
            v = orderbook_json.get(key) or ob.get(key)
            if v is not None:
                p = _to_prob(float(v) if not isinstance(v, (int, float)) else v)
                if p is not None:
                    source_list.append(fallback_name)
                    return p
        return None

    yes_mid = _mid(yes_bid, yes_ask, "yes_fallback_price")
    no_mid = _mid(no_bid, no_ask, "no_fallback_price")
    if yes_mid is None and no_mid is None:
        yes_mid = yes_bid if yes_bid is not None else yes_ask
        no_mid = no_bid if no_bid is not None else no_ask

    has_any = yes_bid is not None or yes_ask is not None or no_bid is not None or no_ask is not None
    two_sided = (yes_bid is not None and yes_ask is not None) or (no_bid is not None and no_ask is not None)
    if not has_any or (require_two_sided and not two_sided):
        return None

    one_sided = not (yes_bid is not None and yes_ask is not None and no_bid is not None and no_ask is not None)
    out: dict[str, Any] = {
        "yes_bid": yes_bid,
        "yes_ask": yes_ask,
        "no_bid": no_bid,
        "no_ask": no_ask,
        "yes_mid": yes_mid,
        "no_mid": no_mid,
        "source": "kalshi",
        "raw": orderbook_json.get("raw") if "raw" in orderbook_json else orderbook_json,
        "source_fields_used": source_list,
        "synthetic": False,
        "synthesized_fields": [],
    }
    if one_sided:
        out["liquidity_status"] = "illiquid"
        out["liquidity_detail"] = "one_sided_orderbook"
    return out


def get_kalshi_quote(orderbook_json: dict) -> Optional[dict[str, Any]]:
    """
    Robust bid/ask extraction with fallbacks. Returns {bid, ask, mid, synthetic} (0-1) or None.
    Uses get_kalshi_best_quotes and maps to yes side for backward compat.
    """
    q = get_kalshi_best_quotes(orderbook_json)
    if q is None or q.get("yes_mid") is None:
        return None
    yes_mid = q["yes_mid"]
    yes_bid, yes_ask = q.get("yes_bid"), q.get("yes_ask")
    synthetic = q.get("synthetic", False)
    if yes_bid is not None and yes_ask is not None:
        return {"bid": yes_bid, "ask": yes_ask, "mid": (yes_bid + yes_ask) / 2.0, "synthetic": synthetic}
    return {"bid": yes_mid, "ask": yes_mid, "mid": yes_mid, "synthetic": synthetic}


def parse_best_quotes(orderbook_json: dict) -> dict[str, Any]:
    """
    Parse Kalshi orderbook into yes_bid, yes_ask, no_bid, no_ask (0-1), and ts.
    API returns bids only; yes_ask = 1 - no_bid/100, no_ask = 1 - yes_bid/100.
    Returns Nones for missing sides; logs once per ticker if missing.
    """
    out: dict[str, Any] = {
        "yes_bid": None,
        "yes_ask": None,
        "no_bid": None,
        "no_ask": None,
        "ts": orderbook_json.get("ts"),
    }
    ob = orderbook_json.get("orderbook") or {}
    yes_levels = ob.get("yes") or []
    no_levels = ob.get("no") or []
    yes_bid_c = _best_bid_cents(yes_levels)
    no_bid_c = _best_bid_cents(no_levels)
    if yes_bid_c is not None:
        out["yes_bid"] = yes_bid_c / 100.0
        out["yes_ask"] = (100.0 - no_bid_c) / 100.0 if no_bid_c is not None else None
    if no_bid_c is not None:
        out["no_bid"] = no_bid_c / 100.0
        out["no_ask"] = (100.0 - yes_bid_c) / 100.0 if yes_bid_c is not None else None

    # Compact one-time log if missing (only in DEBUG)
    if __import__("os").getenv("DEBUG") == "1":
        key = f"{yes_bid_c}_{no_bid_c}"
        if (yes_bid_c is None or no_bid_c is None) and key not in _missing_quotes_logged:
            _missing_quotes_logged.add(key)
            logger.debug("[KALSHI] orderbook missing side: yes_bid=%s no_bid=%s", yes_bid_c, no_bid_c)

    return out


# --- Market universe filter: prefer politics/macro/crypto/companies, exclude sports props ---
KALSHI_TICKER_DENY = frozenset({"KXMVESPORTSMULTIGAMEEXTENDED"})
KALSHI_TITLE_ALLOW_KEYWORDS = (
    "election", "president", "senate", "house", "inflation", "cpi", "fed", "rate", "gdp", "recession",
    "bitcoin", "eth", "crypto", "sec", "ipo", "company", "acquisition", "merger", "congress", "vote",
)
KALSHI_TITLE_DENY_KEYWORDS = (
    "points", "rebounds", "assists", "goals", "over/under", "over under", "wins by", "player",
    "nba", "nhl", "nfl", "mlb", "espn", "touchdown", "rushing", "passing", "yards",
)


def filter_kalshi_markets_for_poly_overlap(markets: list) -> list:
    """
    Filter market list to those likely to overlap with Polymarket (politics/macro/crypto/companies).
    Excludes tickers in KALSHI_TICKER_DENY and titles/tickers matching deny keywords.
    If KALSHI_TITLE_ALLOW_KEYWORDS is non-empty, keeps only titles containing at least one allow keyword.
    """
    out = []
    for m in markets:
        ticker = (m.get("ticker") or "").strip().upper()
        title = (m.get("title") or m.get("subtitle") or "").strip().lower()
        if any(deny in ticker for deny in KALSHI_TICKER_DENY):
            continue
        if any(deny in title or deny in ticker.lower() for deny in KALSHI_TITLE_DENY_KEYWORDS):
            continue
        if KALSHI_TITLE_ALLOW_KEYWORDS and not any(allow in title for allow in KALSHI_TITLE_ALLOW_KEYWORDS):
            continue
        out.append(m)
    return out


def get_open_events(limit: int = 50) -> list:
    """Fetch open events. Cached 30s."""
    url = f"{BASE_URL}/events"
    params = {"status": "open", "limit": limit}
    data = _kalshi_get_json(
        url,
        params=params,
        cache_key=f"kalshi:open_events:{limit}",
        cache=_CACHE_EVENTS,
        cache_ttl=30.0,
    )
    return data.get("events", [])


def get_markets_for_event(event_ticker: str, limit: int = 100) -> list:
    """Fetch markets for event. Cached 60s. Rate-limited by global limiter."""
    time.sleep(0.2)
    url = f"{BASE_URL}/markets"
    params = {"event_ticker": event_ticker, "limit": limit}
    data = _kalshi_get_json(
        url,
        params=params,
        cache_key=f"kalshi:markets_for_event:{event_ticker}:{limit}",
        cache=_CACHE_MARKETS,
        cache_ttl=60.0,
    )
    return data.get("markets", [])


def get_markets(limit: int = 50, status: str = "open") -> dict:
    """Pull list of markets. Uses markets cache 60s."""
    url = f"{BASE_URL}/markets"
    params = {"limit": limit, "status": status}
    return _kalshi_get_json(
        url,
        params=params,
        cache_key=f"kalshi:markets:{limit}:{status}",
        cache=_CACHE_MARKETS,
        cache_ttl=60.0,
    )


def get_markets_page(limit: int = 100, cursor: Optional[str] = None) -> dict:
    """
    Fetch one page of open markets: GET /trade-api/v2/markets?limit=&status=open&cursor=
    Returns {"markets": list of raw API market dicts, "cursor": next cursor or None}.
    """
    url = f"{BASE_URL}/markets"
    params: dict = {"limit": limit, "status": "open"}
    if cursor:
        params["cursor"] = cursor
    data = _kalshi_get_json(
        url,
        params=params,
        cache_key=None,
        cache=None,
    )
    markets = data.get("markets", [])
    next_cursor = data.get("cursor") if isinstance(data.get("cursor"), str) else None
    return {"markets": markets, "cursor": next_cursor}


def get_open_markets_paginated(max_markets: int = 1000) -> list:
    """
    Fetch all open markets using /markets with cursor pagination.
    Returns a list of market dicts (raw API shape). No cache to allow fresh pagination.
    """
    url = f"{BASE_URL}/markets"
    all_markets: list = []
    cursor: Optional[str] = None
    page_size = 100
    while len(all_markets) < max_markets:
        params: dict = {"limit": page_size, "status": "open"}
        if cursor:
            params["cursor"] = cursor
        data = _kalshi_get_json(
            url,
            params=params,
            cache_key=None,
            cache=None,
        )
        markets = data.get("markets", [])
        if not markets:
            break
        all_markets.extend(markets)
        cursor = data.get("cursor") if isinstance(data.get("cursor"), str) else None
        if not cursor or len(markets) < page_size:
            break
        if len(all_markets) >= max_markets:
            break
    return all_markets[:max_markets]


def fetch_kalshi_orderbook(ticker: str, out_status: Optional[dict] = None, verbose: bool = False) -> Optional[dict]:
    """
    Fetch Kalshi orderbook for one market. Single request, no cache.
    Always prints either [KALSHI BOOK PARSED] or [KALSHI BOOK FAIL]; Kalshi statuses are kalshi_* only (no poly_*).
    """
    t = (ticker or "").strip()
    url = f"{BASE_URL}/markets/{t}/orderbook" if t else ""
    if out_status is None:
        out_status = {}
    out_status["url"] = url
    out_status["status_code"] = None
    out_status["response_snippet"] = ""
    fail_status: Optional[str] = None
    parsed_result: Optional[dict] = None
    where = "connectors/kalshi.py:fetch_kalshi_orderbook"
    if verbose:
        logger.debug("[KALSHI ORDERBOOK] url=%s", url or "n/a")
    if not t:
        out_status["status"] = "kalshi_empty_ticker"
        fail_status = "kalshi_empty_ticker"
    else:
        try:
            _rate_limit_wait()
            r = _SESSION.get(url, timeout=15)
            out_status["url"] = r.url
            out_status["status_code"] = r.status_code
            if r.status_code != 200:
                snippet = (r.text or "")[:300]
                try:
                    err = r.json()
                    if isinstance(err, dict) and "message" in err:
                        snippet = str(err.get("message", err))[:300]
                except Exception:
                    pass
                out_status["response_snippet"] = snippet
                out_status["status"] = "kalshi_fetch_failed"
                if r.status_code in (401, 403):
                    out_status["status"] = "kalshi_fetch_failed"
                fail_status = "kalshi_fetch_failed"
            else:
                try:
                    data = r.json()
                except Exception as e:
                    out_status["status"] = "kalshi_fetch_failed"
                    out_status["response_snippet"] = str(e)[:300]
                    fail_status = "kalshi_fetch_failed"
                else:
                    if data is None or not isinstance(data, dict):
                        out_status["status"] = "kalshi_fetch_failed"
                        out_status["response_snippet"] = "response is not a dict"
                        fail_status = "kalshi_fetch_failed"
                    else:
                        try:
                            parsed_result = parse_kalshi_orderbook_structured(data)
                            out_status["status"] = "ok"
                        except Exception as e:
                            out_status["status"] = "kalshi_fetch_failed"
                            out_status["response_snippet"] = str(e)[:300]
                            fail_status = "kalshi_fetch_failed"
        except Exception as e:
            out_status["status"] = "kalshi_fetch_failed"
            out_status["exception_type"] = type(e).__name__
            out_status["exception_message"] = str(e)[:300]
            out_status["response_snippet"] = str(e)[:300]
            fail_status = "kalshi_fetch_failed"
    if parsed_result is None and fail_status is not None:
        url_str = out_status.get("url") or "n/a"
        snippet = (out_status.get("response_snippet") or "")[:120]
        logger.info("[KALSHI BOOK FAIL] ticker=%s where=%s status=%s url=%s snippet=%s",
            t or "(none)", where, fail_status, url_str, repr(snippet))
    return parsed_result if parsed_result is not None else None


def get_orderbook_id_from_market(market: dict) -> Optional[str]:
    """
    Return the unique identifier to use for orderbook fetch. Prefer market_ticker, then ticker.
    Do not use title/slug. Returns None and logs if missing.
    """
    out = (market.get("market_ticker") or market.get("ticker") or "").strip()
    if not out:
        logger.error("[KALSHI] market missing orderbook identifier (no market_ticker or ticker): keys=%s", list(market.keys())[:15])
        return None
    return out


_KALSHI_BOOK_TRY_COUNT = 0
KALSHI_BOOK_DEBUG_MAX = 5


def reset_kalshi_book_debug_count() -> None:
    """Reset [KALSHI BOOK TRY] / debug counters (call at start of opportunity evaluation)."""
    global _KALSHI_BOOK_TRY_COUNT
    _KALSHI_BOOK_TRY_COUNT = 0


def get_orderbook(market_ticker: str, out_error: Optional[dict] = None) -> dict:
    """Pull orderbook for one market. Cached 5s. Use market_ticker or ticker only (not title/slug). On failure, fills out_error if provided (status_code, url, raw_text_snippet, exception_type, exception_message). [KALSHI BOOK FAIL] is printed by caller (main) immediately before missing_book."""
    global _KALSHI_BOOK_TRY_COUNT
    ticker = (market_ticker or "").strip()
    url = f"{BASE_URL}/markets/{ticker}/orderbook" if ticker else "n/a"
    if __import__("os").getenv("DEBUG") == "1" and _KALSHI_BOOK_TRY_COUNT < KALSHI_BOOK_DEBUG_MAX:
        logger.debug("[KALSHI BOOK TRY] ticker=%s url=%s", ticker or "(none)", url)
        _KALSHI_BOOK_TRY_COUNT += 1
    if not ticker:
        logger.error("[KALSHI] get_orderbook called with empty identifier")
        if out_error is not None:
            out_error["url"] = ""
            out_error["status_code"] = None
            out_error["response_snippet"] = ""
            out_error["raw_text_snippet"] = ""
            out_error["exception_type"] = "MissingIdentifier"
            out_error["exception_message"] = "empty identifier"
        raise ValueError("Kalshi orderbook requires a non-empty market_ticker or ticker")
    url = f"{BASE_URL}/markets/{ticker}/orderbook"
    try:
        data = _kalshi_get_json(
            url,
            cache_key=f"kalshi:orderbook:{ticker}",
            cache=_CACHE_ORDERBOOK,
            cache_ttl=5.0,
            out_error=out_error,
        )
        return data
    except Exception as e:
        if out_error is not None:
            out_error.setdefault("raw_text_snippet", (out_error.get("response_snippet") or str(e))[:200])
            out_error.setdefault("exception_message", str(e)[:200])
        raise
