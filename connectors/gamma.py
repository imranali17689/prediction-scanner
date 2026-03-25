import requests
import json
from typing import List, Dict, Any

GAMMA_MARKETS_URL = "https://gamma-api.polymarket.com/markets"
GAMMA_PAGE_SIZE = 100
GAMMA_MAX_MARKETS = 1000


def _fetch_markets_page(limit: int, offset: int) -> List[Dict[str, Any]]:
    """Fetch one page of raw markets from Gamma (no filtering)."""
    params = {
        "active": "true",
        "closed": "false",
        "limit": str(limit),
        "offset": str(offset),
    }
    r = requests.get(GAMMA_MARKETS_URL, params=params, timeout=20)
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, list) else data.get("markets", [])


def _is_good_pricing(m: Dict[str, Any]) -> bool:
    try:
        bid = float(m.get("bestBid") or 0)
        ask = float(m.get("bestAsk") or 0)
        if bid <= 0 or ask <= 0:
            return False
        if bid < 0.05 or ask > 0.95:
            return False
        if (ask - bid) > 0.10:
            return False
        return True
    except Exception:
        return False


def _score_market(m: Dict[str, Any]) -> float:
    for key in ["liquidityNum", "liquidity", "volumeNum", "volume"]:
        v = m.get(key)
        try:
            if v is None:
                continue
            return float(v)
        except Exception:
            continue
    return 0.0


def get_markets(limit: int = 20, offset: int = 0) -> List[Dict[str, Any]]:
    """
    Fetch active markets from Polymarket Gamma API.
    When limit <= GAMMA_PAGE_SIZE, fetches one page. When limit > GAMMA_PAGE_SIZE, paginates
    until limit markets collected or no more results, then filters and sorts.
    Returns a list of market dicts, sorted by liquidity (most liquid first).
    """
    if limit <= GAMMA_PAGE_SIZE and offset == 0:
        page = _fetch_markets_page(limit, 0)
        markets = [m for m in page if m.get("enableOrderBook") and m.get("clobTokenIds") and _is_good_pricing(m)]
        markets = sorted(markets, key=_score_market, reverse=True)
        return markets[:limit]

    # Paginate: collect raw pages until we have enough or no more
    all_raw: List[Dict[str, Any]] = []
    off = 0
    page_size = GAMMA_PAGE_SIZE
    while len(all_raw) < limit:
        page = _fetch_markets_page(page_size, off)
        if not page:
            break
        all_raw.extend(page)
        if len(page) < page_size:
            break
        off += len(page)
        if len(all_raw) >= limit:
            break

    markets = [m for m in all_raw if m.get("enableOrderBook") and m.get("clobTokenIds") and _is_good_pricing(m)]
    markets = sorted(markets, key=_score_market, reverse=True)
    return markets[:limit]

def _parse_maybe_json(value):
    """
    Gamma sometimes returns arrays as JSON strings.
    If value is already a list, return it.
    If it's a string that looks like JSON, json.loads it.
    Otherwise None.
    """
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed
        except Exception:
            return None
    return None

def extract_clob_token_ids(markets: List[Dict[str, Any]], yes_only: bool = True) -> List[str]:
    """
    Extract CLOB token IDs from Gamma markets.

    Docs: clobTokenIds contains [YES_TOKEN_ID, NO_TOKEN_ID].
    We return YES only by default (because /book needs a token_id for one side).
    """
    token_ids: List[str] = []

    for m in markets:
        # Prefer only CLOB-tradable markets
        if m.get("enableOrderBook") is False:
            continue

        clob_ids = m.get("clobTokenIds")
        clob_ids = _parse_maybe_json(clob_ids) if not isinstance(clob_ids, list) else clob_ids

        if not clob_ids or len(clob_ids) < 2:
            continue

        yes_id = str(clob_ids[0])
        no_id  = str(clob_ids[1])

        if yes_only:
            token_ids.append(yes_id)
        else:
            token_ids.extend([yes_id, no_id])

    # de-dupe preserve order
    seen = set()
    uniq = []
    for tid in token_ids:
        if tid not in seen:
            seen.add(tid)
            uniq.append(tid)
    return uniq
