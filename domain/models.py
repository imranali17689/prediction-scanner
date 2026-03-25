"""
Domain models (dataclasses) for markets, quotes, matches, opportunities, and run stats.
Shapes align with current dicts used in main.py for a drop-in refactor.
"""
from dataclasses import dataclass, field
from typing import Any, TypedDict

from domain.statuses import Provider, QuoteStatus


class QuoteDict(TypedDict, total=False):
    """Canonical quote dict used by both providers. Missing sides are None."""
    yes_bid: float | None
    yes_ask: float | None
    no_bid: float | None
    no_ask: float | None
    source: str  # "kalshi" or "polymarket"
    raw: dict[str, Any] | None
    liquidity_status: str
    liquidity_detail: str


@dataclass
class Market:
    """Generic market (Poly or Kalshi). Holds raw API-shaped dict for now."""
    raw: dict[str, Any]

    def get(self, key: str, default: Any = None) -> Any:
        return self.raw.get(key, default)


@dataclass
class Quote:
    """Best bid/ask quote for one side (poly or kalshi). Kalshi may set no_bid/no_ask for no side."""
    bid: float | None
    ask: float | None
    mid: float | None = None
    bid_sz: float | None = None
    ask_sz: float | None = None
    synthetic: bool = False
    source_fields_used: list[str] = field(default_factory=list)
    provider: Provider | None = None
    status: QuoteStatus | None = None
    no_bid: float | None = None
    no_ask: float | None = None


@dataclass
class MatchCandidate:
    """A Poly–Kalshi match candidate (before orderbook fetch)."""
    poly_market: dict[str, Any]
    kalshi_market: dict[str, Any]
    poly_question: str
    kalshi_question: str
    score: float
    poly_topic: str = ""
    kalshi_topic: str = ""
    poly_politics_subtopic: str | None = None
    kalshi_politics_subtopic: str | None = None


@dataclass
class Opportunity:
    """Normalized accepted opportunity (for run report and structured output)."""
    id: str
    poly_market_id: str
    kalshi_market_id: str
    poly_price: float
    kalshi_price: float
    edge_raw: float
    edge_slippage: float
    similarity: float
    trade_size: float
    liquidity_score: float
    score: float
    timestamp: float
    score_components: dict[str, Any] = field(default_factory=dict)
    confidence_tier: str = "low"
    confidence_details: dict[str, Any] = field(default_factory=dict)

    def to_report_dict(self) -> dict[str, Any]:
        """Serialize for run report top_opportunities (no webhook/secret data)."""
        out: dict[str, Any] = {
            "id": self.id,
            "poly_market_id": self.poly_market_id,
            "kalshi_market_id": self.kalshi_market_id,
            "poly_price": self.poly_price,
            "kalshi_price": self.kalshi_price,
            "edge_raw": self.edge_raw,
            "edge_slippage": self.edge_slippage,
            "similarity": self.similarity,
            "trade_size": self.trade_size,
            "liquidity_score": self.liquidity_score,
            "score": self.score,
            "timestamp": self.timestamp,
            "confidence_tier": self.confidence_tier,
        }
        if self.score_components:
            out["score_components"] = dict(self.score_components)
        if self.confidence_details:
            out["confidence_details"] = dict(self.confidence_details)
        return out


@dataclass
class RunStats:
    """Aggregate stats for one pipeline run."""
    total_poly_markets_collected: int = 0
    total_kalshi_markets_collected: int = 0
    evaluated_matches: int = 0
    kept_opps_real: int = 0
    kept_opps_synth: int = 0
    skipped_bad_match: int = 0
    skipped_topic_mismatch: int = 0
    time_to_fetch_poly_sec: float = 0.0
    time_to_fetch_kalshi_sec: float = 0.0
