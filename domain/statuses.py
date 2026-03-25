"""
Typed status enums for quote fetch and edge evaluation.
Provider-neutral: use QuoteStatus + Provider instead of poly_* / kalshi_*.
"""
from enum import StrEnum, auto
from typing import Optional


class Provider(StrEnum):
    POLY = auto()
    KALSHI = auto()


class QuoteStatus(StrEnum):
    """Status of a single quote/book fetch. Provider-neutral."""

    OK = auto()
    FETCH_ERROR = auto()
    EMPTY_TICKER = auto()
    PARSE_ERROR = auto()
    MISSING_SIDE = auto()
    ONE_SIDED_ORDERBOOK = auto()
    ILLIQUID = auto()
    QUOTES_NONE = auto()  # Book parsed but best quotes returned None


class RejectReason(StrEnum):
    """Reason an opportunity was rejected (edge evaluation)."""

    missing_quote_side = auto()
    bad_mid = auto()
    spread_too_wide = auto()
    insufficient_liquidity = auto()
    illiquid = auto()
    edge_below_threshold = auto()
    fee_adjusted_negative = auto()
    fetch_failed = auto()
    one_sided_orderbook = auto()
    kalshi_quotes_none = auto()
    accepted = auto()


class EdgeStatus(StrEnum):
    """Overall outcome of edge evaluation for one candidate."""

    accepted = auto()
    rejected = auto()
    skipped_fetch_failed = auto()
    skipped_illiquid = auto()
    skipped_plausibility = auto()


def map_provider_status(provider: Provider, status_str: Optional[str]) -> QuoteStatus:
    """Map connector/legacy status string to provider-neutral QuoteStatus."""
    if status_str is None or status_str == "":
        return QuoteStatus.FETCH_ERROR
    s = (status_str or "").strip().lower()
    if s in ("ok", "poly_ok", "kalshi_ok"):
        return QuoteStatus.OK
    if s in ("kalshi_empty_ticker",):
        return QuoteStatus.EMPTY_TICKER
    if s in ("kalshi_parse_error", "kalshi_exception", "kalshi_fetch_failed", "kalshi_parse_failed"):
        return QuoteStatus.FETCH_ERROR
    if s.startswith("kalshi_http_") or s == "kalshi_auth_error":
        return QuoteStatus.FETCH_ERROR
    if s in ("poly_fetch_failed", "poly_no_token"):
        return QuoteStatus.FETCH_ERROR if "fetch" in s else QuoteStatus.MISSING_SIDE
    if s == "one_sided_orderbook":
        return QuoteStatus.ONE_SIDED_ORDERBOOK
    if s in ("illiquid", "kalshi_quotes_none"):
        return QuoteStatus.ILLIQUID if s == "illiquid" else QuoteStatus.QUOTES_NONE
    return QuoteStatus.FETCH_ERROR
