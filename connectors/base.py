"""
Provider-agnostic interface for prediction market connectors.
"""
from typing import Protocol

from domain.models import Market, Quote
from domain.statuses import Provider


class ProviderClient(Protocol):
    """Protocol for a prediction market provider: fetch markets and quote per market."""

    provider: Provider

    def fetch_markets(self, limit: int) -> list[Market]:
        """Fetch up to `limit` markets from the provider. Returns list of Market (each with .raw dict)."""
        ...

    def fetch_quote(self, market: Market) -> tuple[Quote | None, dict]:
        """
        Fetch best quote for one market. Returns (Quote or None, status_dict).
        status_dict has at least "status"; may have "url", "status_code", "response_snippet" for debug.
        """
        ...
