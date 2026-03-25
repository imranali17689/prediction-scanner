import os
from dataclasses import dataclass
from typing import List, Optional

from connectors.kalshi import get_markets, get_orderbook as kalshi_orderbook, get_kalshi_best_quotes, reset_kalshi_debug_count, filter_kalshi_markets_for_poly_overlap, get_orderbook_id_from_market
from connectors.polymarket import get_orderbook as poly_orderbook
from utils.normalize import polymarket_best_bid_ask, POLY_MIN_SIZE

def _debug() -> bool:
    return os.getenv("DEBUG") == "1"

# Kalshi liquidity/sanity filters (configurable)
KALSHI_MAX_SPREAD = 0.25
KALSHI_SKIP_ASK_BELOW = 0.02
KALSHI_SKIP_BID_ABOVE = 0.98
KALSHI_MIN_NOTIONAL = 50.0  # min $ at best (price * size) if size available

# Polymarket MVP filtering: absolute spread and mid bounds
POLY_MAX_SPREAD_ABS = 0.10   # fail if spread > this (debug can use 0.20)
POLY_MAX_SPREAD_ABS_DEBUG = 0.20
POLY_MID_MIN, POLY_MID_MAX = 0.05, 0.95

@dataclass
class GapSignal:
    name: str
    detail: str
    score: float

def scan_kalshi_top_markets(n: int = 5) -> List[GapSignal]:
    out: List[GapSignal] = []
    raw = get_markets(limit=max(200, n * 3), status="open").get("markets", [])
    before_filter_count = len(raw)
    filtered = filter_kalshi_markets_for_poly_overlap(raw)
    after_filter_count = len(filtered)
    fallback_used = 0
    if after_filter_count == 0:
        if _debug():
            print("[KALSHI FILTER] 0 markets after filter, falling back to unfiltered top N")
        markets = raw[:n]
        fallback_used = 1
    else:
        markets = filtered[:n]
    if not markets:
        return [GapSignal("NO_MARKETS", "No open markets returned", 0.0)]

    reset_kalshi_debug_count()
    events_fetched = 0
    markets_fetched = len(markets)
    valid_quotes = 0
    synthetic_quotes = 0
    skipped_missing_quotes = 0
    skipped_filters = 0
    examples: List[dict] = []

    for m in markets[:n]:
        ticker = get_orderbook_id_from_market(m)
        if not ticker:
            continue

        try:
            ob = kalshi_orderbook(ticker)
        except Exception:
            skipped_missing_quotes += 1
            continue
        q = get_kalshi_best_quotes(ob)
        if q is None or q.get("yes_mid") is None:
            skipped_missing_quotes += 1
            continue
        if q.get("synthetic"):
            synthetic_quotes += 1
        yes_bid = q.get("yes_bid")
        yes_ask = q.get("yes_ask")
        bid_p = yes_bid if yes_bid is not None else q["yes_mid"]
        ask_p = yes_ask if yes_ask is not None else q["yes_mid"]
        no_bid = q.get("no_bid")
        no_ask = q.get("no_ask")

        spread = ask_p - bid_p
        if spread > KALSHI_MAX_SPREAD:
            skipped_filters += 1
            continue
        if ask_p < KALSHI_SKIP_ASK_BELOW or bid_p > KALSHI_SKIP_BID_ABOVE:
            skipped_filters += 1
            continue

        # Optional: min notional at best (orderbook levels don't always have size; skip check if missing)
        # We don't have size in parse_best_quotes yet - skip min notional for this pass to keep simple

        valid_quotes += 1
        if yes_bid is not None and no_bid is not None:
            gap = 1.0 - (yes_bid + no_bid)
        else:
            gap = abs(spread)
        title = (m.get("title") or m.get("subtitle") or ticker or "")[:60]
        yb_s = f"{yes_bid:.3f}" if yes_bid is not None else "n/a"
        ya_s = f"{yes_ask:.3f}" if yes_ask is not None else "n/a"
        nb_s = f"{no_bid:.3f}" if no_bid is not None else "n/a"
        na_s = f"{no_ask:.3f}" if no_ask is not None else "n/a"
        out.append(GapSignal(
            name=f"KALSHI {ticker}",
            detail=f"yes_bid={yb_s}, yes_ask={ya_s}, no_bid={nb_s}, no_ask={na_s}, gap={gap:.3f}",
            score=abs(gap),
        ))
        if len(examples) < 5:
            examples.append({
                "title": title,
                "yes_bid": yes_bid,
                "yes_ask": yes_ask,
                "no_bid": no_bid,
                "no_ask": no_ask,
            })

    print("[KALSHI SUMMARY] before_filter=%d after_filter=%d fallback_used=%d markets_fetched=%d valid_quotes=%d synthetic_quotes=%d skipped_missing=%d skipped_filters=%d" % (
        before_filter_count, after_filter_count, fallback_used, markets_fetched, valid_quotes, synthetic_quotes, skipped_missing_quotes, skipped_filters))
    if _debug():
        for i, ex in enumerate(examples[:5], 1):
            yb, ya = ex.get("yes_bid"), ex.get("yes_ask")
            nb, na = ex.get("no_bid"), ex.get("no_ask")
            print("  [KALSHI EXAMPLE %d] %s | yes_bid=%s yes_ask=%s no_bid=%s no_ask=%s" % (
                i, ex["title"],
                f"{yb:.3f}" if yb is not None else "n/a",
                f"{ya:.3f}" if ya is not None else "n/a",
                f"{nb:.3f}" if nb is not None else "n/a",
                f"{na:.3f}" if na is not None else "n/a"))

    out.sort(key=lambda x: x.score, reverse=True)
    return out

def _poly_raw_snapshot(token_id: str, book: dict, bid: Optional[float], ask: Optional[float]) -> None:
    """Print compact raw top-of-book snapshot (first 5 bids/asks + computed best) for diagnostics."""
    bids = book.get("bids") or []
    asks = book.get("asks") or []
    bid5 = bids[:5]
    ask5 = asks[:5]
    print(f"[POLY RAW] token_id={token_id} | computed best_bid={bid} best_ask={ask}")
    print(f"  bids[:5]={bid5}")
    print(f"  asks[:5]={ask5}")


def scan_polymarket_tokens(token_ids: List[str]) -> List[GapSignal]:
    out: List[GapSignal] = []
    total = 0
    request_failed = 0
    missing_book = 0
    missing_quotes = 0
    low_size = 0
    wide_spread = 0
    bad_mid = 0
    kept = 0
    skip_lines_printed = 0
    raw_snapshots_printed = 0
    max_skip_lines = 10
    max_raw_snapshots = 3
    max_spread_abs = POLY_MAX_SPREAD_ABS_DEBUG if _debug() else POLY_MAX_SPREAD_ABS

    for token_id in token_ids:
        total += 1
        try:
            book = poly_orderbook(token_id)
        except Exception:
            request_failed += 1
            continue

        bids_raw = book.get("bids") or []
        asks_raw = book.get("asks") or []
        if not bids_raw and not asks_raw:
            missing_book += 1
            if _debug() and raw_snapshots_printed < max_raw_snapshots:
                _poly_raw_snapshot(token_id, book, None, None)
                raw_snapshots_printed += 1
            continue

        bid, ask, bid_sz, ask_sz = polymarket_best_bid_ask(book)

        if bid is None or ask is None:
            missing_quotes += 1
            if _debug():
                if skip_lines_printed < max_skip_lines:
                    spread_val = (ask - bid) if (bid is not None and ask is not None) else None
                    mid_val = (bid + ask) / 2 if (bid is not None and ask is not None) else None
                    print(f"[POLY SKIP] reason=missing_quotes bid={bid} ask={ask} spread={spread_val} mid={mid_val} bid_sz={bid_sz} ask_sz={ask_sz}")
                    skip_lines_printed += 1
                if raw_snapshots_printed < max_raw_snapshots:
                    _poly_raw_snapshot(token_id, book, bid, ask)
                    raw_snapshots_printed += 1
            continue

        bid_sz_val = bid_sz if bid_sz is not None else 0.0
        ask_sz_val = ask_sz if ask_sz is not None else 0.0
        spread = ask - bid
        mid = (bid + ask) / 2

        if bid_sz_val < POLY_MIN_SIZE or ask_sz_val < POLY_MIN_SIZE:
            low_size += 1
            if _debug() and skip_lines_printed < max_skip_lines:
                print(f"[POLY SKIP] reason=low_size bid={bid:.3f} ask={ask:.3f} spread={spread:.3f} mid={mid:.3f} bid_sz={bid_sz_val:.0f} ask_sz={ask_sz_val:.0f}")
                skip_lines_printed += 1
            if _debug() and raw_snapshots_printed < max_raw_snapshots:
                _poly_raw_snapshot(token_id, book, bid, ask)
                raw_snapshots_printed += 1
            continue

        if mid < POLY_MID_MIN or mid > POLY_MID_MAX:
            bad_mid += 1
            if _debug() and skip_lines_printed < max_skip_lines:
                print(f"[POLY SKIP] reason=bad_mid bid={bid:.3f} ask={ask:.3f} spread={spread:.3f} mid={mid:.3f} bid_sz={bid_sz_val:.0f} ask_sz={ask_sz_val:.0f}")
                skip_lines_printed += 1
            if _debug() and raw_snapshots_printed < max_raw_snapshots:
                _poly_raw_snapshot(token_id, book, bid, ask)
                raw_snapshots_printed += 1
            continue

        if spread > max_spread_abs:
            wide_spread += 1
            if _debug() and skip_lines_printed < max_skip_lines:
                print(f"[POLY SKIP] reason=wide_spread bid={bid:.3f} ask={ask:.3f} spread={spread:.3f} mid={mid:.3f} bid_sz={bid_sz_val:.0f} ask_sz={ask_sz_val:.0f}")
                skip_lines_printed += 1
            if _debug() and raw_snapshots_printed < max_raw_snapshots:
                _poly_raw_snapshot(token_id, book, bid, ask)
                raw_snapshots_printed += 1
            continue

        kept += 1
        # Dumb liquidity detection: large size at extreme prices
        if bid_sz is not None and bid <= 0.02 and bid_sz > 10000:
            out.append(GapSignal(name="POLY CHEAP YES", detail=f"bid={bid}({bid_sz}), ask={ask}({ask_sz}), spread={spread}", score=float(bid_sz)))
        if ask_sz is not None and ask >= 0.98 and ask_sz > 10000:
            out.append(GapSignal(name="POLY CHEAP NO", detail=f"bid={bid}({bid_sz}), ask={ask}({ask_sz}), spread={spread}", score=float(ask_sz)))
        liq = min(bid_sz_val, ask_sz_val)
        score = liq / spread if spread > 0 else 0.0
        out.append(GapSignal(
            name=f"POLY token={token_id}",
            detail=f"bid={bid:.3f}({bid_sz_val:.0f}), ask={ask:.3f}({ask_sz_val:.0f}), mid={mid:.3f}, spread={spread:.3f}, liq={liq:.1f}",
            score=score,
        ))

    print(f"[POLY SUMMARY] total={total} request_failed={request_failed} missing_book={missing_book} missing_quotes={missing_quotes} low_size={low_size} wide_spread={wide_spread} bad_mid={bad_mid} kept={kept}")
    out.sort(key=lambda x: x.score, reverse=True)
    return out
