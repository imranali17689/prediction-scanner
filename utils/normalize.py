from typing import List, Optional, Tuple

def top_of_book_price_size(levels) -> Tuple[Optional[float], Optional[float]]:
    """
    Read top-of-book (price, size) from levels.
    Handles list/tuple format [price, size] or dict format {"price": ..., "size": ...} / {"amount": ...}.
    Returns (price, size) or (None, None) if empty or unparseable.
    """
    if not levels:
        return None, None
    first = levels[0]
    price = None
    size = None
    if isinstance(first, (list, tuple)) and len(first) >= 2:
        try:
            price = float(first[0])
            size = float(first[1])
        except (TypeError, ValueError):
            pass
    elif isinstance(first, dict):
        try:
            p = first.get("price")
            if p is not None:
                price = float(p)
            s = first.get("size") or first.get("amount")
            if s is not None:
                size = float(s)
        except (TypeError, ValueError):
            pass
    return price, size

def best_price_from_levels(levels) -> Optional[float]:
    """
    levels usually look like [[price, size], [price, size], ...]
    Return best price (top of book).
    """
    if not levels:
        return None
    first = levels[0]
    if isinstance(first, dict):
        return float(first.get("price"))
    return float(first[0])

def kalshi_best_yes_bid(orderbook: dict) -> Optional[float]:
    yes_levels = orderbook.get("orderbook", {}).get("yes", [])
    return best_price_from_levels(yes_levels)

def kalshi_best_no_bid(orderbook: dict) -> Optional[float]:
    no_levels = orderbook.get("orderbook", {}).get("no", [])
    return best_price_from_levels(no_levels)

# --- Polymarket CLOB: best bid = highest bid price, best ask = lowest ask price, prices 0..1, sizes floats ---

POLY_MIN_SIZE = 50

def _parse_poly_level(level) -> Tuple[Optional[float], Optional[float]]:
    """Parse one level to (price, size) with price clamped to 0..1, size as float."""
    price, size = None, None
    if isinstance(level, (list, tuple)) and len(level) >= 2:
        try:
            price = float(level[0])
            size = float(level[1])
        except (TypeError, ValueError):
            pass
    elif isinstance(level, dict):
        try:
            p = level.get("price")
            if p is not None:
                price = float(p)
            s = level.get("size") or level.get("amount")
            if s is not None:
                size = float(s)
        except (TypeError, ValueError):
            pass
    if price is not None and (price < 0 or price > 1):
        price = max(0.0, min(1.0, price))
    return price, size

def _best_from_bids(levels: list) -> Tuple[Optional[float], Optional[float]]:
    """Best bid = highest price; return (best_bid_price, best_bid_size)."""
    best_price, best_size = None, None
    for lev in levels:
        p, s = _parse_poly_level(lev)
        if p is None:
            continue
        if best_price is None or p > best_price:
            best_price = p
            best_size = s
    return best_price, best_size

def _best_from_asks(levels: list) -> Tuple[Optional[float], Optional[float]]:
    """Best ask = lowest price; return (best_ask_price, best_ask_size)."""
    best_price, best_size = None, None
    for lev in levels:
        p, s = _parse_poly_level(lev)
        if p is None:
            continue
        if best_price is None or p < best_price:
            best_price = p
            best_size = s
    return best_price, best_size

def polymarket_best_bid_ask(book: dict) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    """
    Return (bid_price, ask_price, bid_size, ask_size) from Polymarket CLOB book.
    best_bid = highest bid price, best_ask = lowest ask price; prices in 0..1, sizes as floats.
    """
    bids = book.get("bids") or []
    asks = book.get("asks") or []
    bid_price, bid_size = _best_from_bids(bids)
    ask_price, ask_size = _best_from_asks(asks)
    return bid_price, ask_price, bid_size, ask_size


def polymarket_bid_ask_levels(book: dict) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """
    Return (bids_levels, asks_levels) for slippage: list of (price, size), bids best-first (desc),
    asks best-first (asc). Prices 0..1, sizes as floats (contracts). Empty list if no levels.
    """
    bids_raw = book.get("bids") or []
    asks_raw = book.get("asks") or []
    bids_levels: List[Tuple[float, float]] = []
    for lev in bids_raw:
        p, s = _parse_poly_level(lev)
        if p is not None and s is not None and s > 0:
            bids_levels.append((p, s))
    asks_levels: List[Tuple[float, float]] = []
    for lev in asks_raw:
        p, s = _parse_poly_level(lev)
        if p is not None and s is not None and s > 0:
            asks_levels.append((p, s))
    bids_levels.sort(key=lambda x: -x[0])
    asks_levels.sort(key=lambda x: x[0])
    return bids_levels, asks_levels
