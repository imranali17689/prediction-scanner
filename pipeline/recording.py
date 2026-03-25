"""
Recording provider clients: wrap real clients and record every fetch_quote for snapshot.
Used only when --snapshot-out is set; no behavior change otherwise.
"""
from domain.models import Market, Quote
from domain.statuses import Provider

from pipeline.snapshot import market_id


class RecordingPolyClient:
    """Wraps a Poly client and records (key -> (quote, status)) for each fetch_quote."""

    provider = Provider.POLY

    def __init__(self, inner, record: dict):
        self._inner = inner
        self._record = record

    def fetch_markets(self, limit: int) -> list[Market]:
        return self._inner.fetch_markets(limit)

    def fetch_quote(self, market: Market) -> tuple[Quote | None, dict]:
        quote, status = self._inner.fetch_quote(market)
        key = f"{Provider.POLY}:{market_id(Provider.POLY, market.raw)}"
        self._record[key] = (quote, status)
        return quote, status


class RecordingKalshiClient:
    """Wraps a Kalshi client and records (key -> (quote, status)) for each fetch_quote."""

    provider = Provider.KALSHI

    def __init__(self, inner, record: dict):
        self._inner = inner
        self._record = record

    def fetch_markets(self, limit: int) -> list[Market]:
        return self._inner.fetch_markets(limit)

    def fetch_quote(self, market: Market) -> tuple[Quote | None, dict]:
        quote, status = self._inner.fetch_quote(market)
        key = f"{Provider.KALSHI}:{market_id(Provider.KALSHI, market.raw)}"
        self._record[key] = (quote, status)
        return quote, status

    @property
    def last_raw_kalshi_list(self) -> list:
        return self._inner.last_raw_kalshi_list

    def apply_poly_overlap_filter(self, kalshi_markets: list[Market]) -> list[Market]:
        return self._inner.apply_poly_overlap_filter(kalshi_markets)
