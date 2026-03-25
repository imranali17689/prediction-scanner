"""Pipeline phases: fetch, match, evaluate, persist."""

from pipeline.fetch import fetch_polymarket, fetch_kalshi, fetch_all_markets
from pipeline.match import perform_matching, build_candidates
from pipeline.evaluate import evaluate_candidates
from pipeline.persist import persist_opportunities

__all__ = [
    "fetch_polymarket",
    "fetch_kalshi",
    "fetch_all_markets",
    "perform_matching",
    "build_candidates",
    "evaluate_candidates",
    "persist_opportunities",
]
