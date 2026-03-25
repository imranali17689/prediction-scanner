"""
Replay mode: run match + evaluate from a snapshot (no network).
Deterministic: same snapshot -> same results.
"""
import time
from collections import Counter
from typing import Any

from domain.models import Market, Quote, QuoteDict
from domain.statuses import Provider

from pipeline.snapshot import load_snapshot, market_id
from pipeline.match import build_candidates
from pipeline.evaluate import evaluate_candidates


def _quote_to_quote_dict(quote: Quote | None, source: str) -> QuoteDict | None:
    """Convert stored Quote to QuoteDict for evaluate (single path)."""
    if quote is None:
        return None
    return {
        "yes_bid": quote.bid,
        "yes_ask": quote.ask,
        "no_bid": getattr(quote, "no_bid", None),
        "no_ask": getattr(quote, "no_ask", None),
        "source": source,
        "raw": None,
    }


def _quote_or_dict_to_quote_dict(value: Quote | dict | None, source: str) -> QuoteDict | None:
    """Return QuoteDict from either stored Quote or already-dict (e.g. from newer snapshots)."""
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    return _quote_to_quote_dict(value, source)


class ReplayPolyClient:
    """ProviderClient that returns markets and quotes from snapshot (no network)."""

    provider = Provider.POLY

    def __init__(
        self,
        markets: list[Market],
        quotes_by_key: dict[str, tuple[Quote | None, dict]],
        status_collector: dict[str, Counter] | None = None,
    ):
        self._markets = markets
        self._quotes = quotes_by_key
        self._status_collector = status_collector

    def fetch_markets(self, limit: int) -> list[Market]:
        return self._markets[:limit]

    def fetch_quote(self, market: Market) -> tuple[QuoteDict | None, dict]:
        mid = market_id(Provider.POLY, market.raw)
        key = f"{Provider.POLY.name}:{mid}"
        if key not in self._quotes:
            key = f"{Provider.POLY}:{mid}"
        if key not in self._quotes:
            st = "replay_missing"
            if self._status_collector is not None:
                self._status_collector.setdefault("POLY", Counter())[st] += 1
            return (None, {"status": st})
        quote, status_dict = self._quotes[key]
        st = (status_dict.get("status") if isinstance(status_dict, dict) else None) or "ok"
        if self._status_collector is not None:
            self._status_collector.setdefault("POLY", Counter())[st] += 1
        qdict = _quote_or_dict_to_quote_dict(quote, "polymarket")
        return (qdict, status_dict)


class ReplayKalshiClient:
    """ProviderClient that returns markets and quotes from snapshot (no network)."""

    provider = Provider.KALSHI

    def __init__(
        self,
        markets: list[Market],
        quotes_by_key: dict[str, tuple[Quote | None, dict]],
        status_collector: dict[str, Counter] | None = None,
    ):
        self._markets = markets
        self._quotes = quotes_by_key
        self._status_collector = status_collector

    def fetch_markets(self, limit: int) -> list[Market]:
        return self._markets[:limit]

    def fetch_quote(self, market: Market) -> tuple[QuoteDict | None, dict]:
        mid = market_id(Provider.KALSHI, market.raw)
        key = f"{Provider.KALSHI.name}:{mid}"
        if key not in self._quotes:
            key = f"{Provider.KALSHI}:{mid}"
        if key not in self._quotes:
            st = "replay_missing"
            if self._status_collector is not None:
                self._status_collector.setdefault("KALSHI", Counter())[st] += 1
            return (None, {"status": st})
        quote, status_dict = self._quotes[key]
        st = (status_dict.get("status") if isinstance(status_dict, dict) else None) or "ok"
        if self._status_collector is not None:
            self._status_collector.setdefault("KALSHI", Counter())[st] += 1
        qdict = _quote_or_dict_to_quote_dict(quote, "kalshi")
        if isinstance(qdict, dict) and not isinstance(quote, dict):
            qdict.setdefault("yes_mid", getattr(quote, "mid", None))
            qdict.setdefault("synthetic", getattr(quote, "synthetic", False))
            qdict.setdefault("source_fields_used", list(getattr(quote, "source_fields_used", None) or []))
        return (qdict, status_dict)


def run_replay(
    snapshot_path: str,
    *,
    replay_limit: int | None = None,
    allowed_topics: set | frozenset = frozenset({"geopolitics"}),
    match_similarity_min: float = 0.65,
    max_edge_candidates: int = 20,
    edge_threshold: float = -1.0,
    edge_threshold_synth: float = -1.0,
    opp_fee_assumption: float = 0.01,
    opp_min_liquidity: float = 50.0,
    max_spread_pct: float = 0.20,
    trade_sizes: list[float] | None = None,
    max_slippage_bps: int = 200,
    min_score: float = 0.0,
    explain: bool = False,
    use_embeddings: bool = False,
    embed_model: str = "all-MiniLM-L6-v2",
    text_weight: float = 0.5,
    embed_weight: float = 0.5,
    enable_blocking: bool = True,
) -> dict:
    """
    Load snapshot, run build_candidates + evaluate_candidates with replay clients (no network).
    Returns dict: run_id, timestamp_iso, opportunities, accepted_records, rejected_records,
    evaluated_matches, skipped_bad_match, kept_opps_real, kept_opps_synth, run_stats, timing_sec.
    """
    t0 = time.time()
    run_id, timestamp_iso, markets_by_provider, quotes_lookup = load_snapshot(snapshot_path)
    poly_markets_raw = [m.raw for m in markets_by_provider.get(Provider.POLY, [])]
    kalshi_markets_raw = [m.raw for m in markets_by_provider.get(Provider.KALSHI, [])]
    if replay_limit is not None:
        poly_markets_raw = poly_markets_raw[:replay_limit]
        kalshi_markets_raw = kalshi_markets_raw[:replay_limit]
    match_result = build_candidates(
        poly_markets_raw,
        kalshi_markets_raw,
        allowed_topics=allowed_topics,
        match_similarity_min=match_similarity_min,
        use_embeddings=use_embeddings,
        embed_model=embed_model,
        text_weight=text_weight,
        embed_weight=embed_weight,
        enable_blocking=enable_blocking,
    )
    matches = match_result["matches"]
    if replay_limit is not None:
        matches = matches[:replay_limit]
    status_collector: dict[str, Counter] = {}
    replay_poly = ReplayPolyClient(
        markets_by_provider.get(Provider.POLY, []), quotes_lookup, status_collector=status_collector
    )
    replay_kalshi = ReplayKalshiClient(
        markets_by_provider.get(Provider.KALSHI, []), quotes_lookup, status_collector=status_collector
    )
    clients_by_provider = {Provider.POLY: replay_poly, Provider.KALSHI: replay_kalshi}
    if trade_sizes is None:
        trade_sizes = [25.0, 50.0, 100.0]
    results = evaluate_candidates(
        matches=matches,
        poly_markets=poly_markets_raw,
        kalshi_markets=kalshi_markets_raw,
        clients_by_provider=clients_by_provider,
        max_edge_candidates=max_edge_candidates,
        edge_threshold=edge_threshold,
        edge_threshold_synth=edge_threshold_synth,
        opp_fee_assumption=opp_fee_assumption,
        opp_min_liquidity=opp_min_liquidity,
        match_similarity_min=match_similarity_min,
        max_spread_pct=max_spread_pct,
        trade_sizes=trade_sizes,
        max_slippage_bps=max_slippage_bps,
        min_score=min_score,
        debug=False,
        explain=explain,
    )
    timing_sec = time.time() - t0
    run_stats = {
        "total_poly_markets_collected": len(poly_markets_raw),
        "total_kalshi_markets_collected": len(kalshi_markets_raw),
        "evaluated_matches": results["evaluated_matches"],
        "kept_opps_real": results["kept_opps_real"],
        "kept_opps_synth": results["kept_opps_synth"],
        "skipped_bad_match": results["skipped_bad_match"],
        "skipped_topic_mismatch": match_result.get("skipped_topic_mismatch", 0),
        "blocked_count": match_result.get("blocked_count", 0),
        "time_to_fetch_poly_sec": 0.0,
        "time_to_fetch_kalshi_sec": 0.0,
    }
    quote_status_histogram_by_provider = {k: dict(v) for k, v in status_collector.items()}
    return {
        "run_id": run_id,
        "timestamp_iso": timestamp_iso,
        "opportunities": results["opportunities"],
        "opportunities_legacy": results.get("opportunities_legacy", []),
        "accepted_records": results["accepted_records"],
        "rejected_records": results["rejected_records"],
        "evaluated_matches": results["evaluated_matches"],
        "skipped_bad_match": results["skipped_bad_match"],
        "kept_opps_real": results["kept_opps_real"],
        "kept_opps_synth": results["kept_opps_synth"],
        "run_stats": run_stats,
        "match_result": match_result,
        "timing_sec": timing_sec,
        "quote_status_histogram_by_provider": quote_status_histogram_by_provider,
        "scored_candidates": results.get("scored_candidates", []),
    }
