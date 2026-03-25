"""
Opportunity scoring: normalized 0–100 score + component breakdown.
Used for ranking; attached to each decision for --explain and --top-out.
"""
from typing import Any


def clamp(x: float, lo: float, hi: float) -> float:
    """Clamp x to [lo, hi]."""
    return max(lo, min(hi, float(x)))


def score_opportunity(
    edge_slippage: float,
    similarity: float,
    liq_factor: float,
    spread_bps: float,
    risk_flags: dict[str, bool],
) -> tuple[float, dict[str, Any]]:
    """
    Normalized 0–100 score from edge (slippage), similarity, liquidity, spread and risk.
    edge_slippage: price units (e.g. 0.032 = 3.2%); converted to bps internally.
    similarity, liq_factor: in [0, 1].
    risk_flags: one_sided, stale, missing_side (each adds penalty).
    Returns (score, components_dict).
    """
    edge_bps = edge_slippage * 10_000.0
    # A) edge_points: 50 bps -> 50 pts, cap 50
    edge_points = clamp(edge_bps / 50.0 * 50.0, 0.0, 50.0) if edge_bps > 0 else 0.0
    # B) liquidity_points: liq_factor in [0,1] -> up to 25 pts
    liquidity_points = clamp(liq_factor * 25.0, 0.0, 25.0)
    # C) similarity_points: only reward above 0.6, cap 15
    similarity_points = clamp((similarity - 0.6) / 0.4 * 15.0, 0.0, 15.0)
    # D) spread_penalty: 200 bps spread -> 10 pt penalty
    spread_penalty = clamp(spread_bps / 200.0 * 10.0, 0.0, 10.0)
    # risk_penalty: one_sided +10, stale +10, missing_side +5, cap 20
    risk_penalty = 0.0
    if risk_flags.get("one_sided"):
        risk_penalty += 10.0
    if risk_flags.get("stale"):
        risk_penalty += 10.0
    if risk_flags.get("missing_side"):
        risk_penalty += 5.0
    risk_penalty = clamp(risk_penalty, 0.0, 20.0)
    total = clamp(
        edge_points + liquidity_points + similarity_points - spread_penalty - risk_penalty,
        0.0,
        100.0,
    )
    components: dict[str, Any] = {
        "edge_bps": round(edge_bps, 4),
        "edge_points": round(edge_points, 4),
        "liq_factor": round(liq_factor, 4),
        "liquidity_points": round(liquidity_points, 4),
        "similarity": round(similarity, 4),
        "similarity_points": round(similarity_points, 4),
        "spread_bps": round(spread_bps, 4),
        "spread_penalty": round(spread_penalty, 4),
        "risk_flags": dict(risk_flags),
        "risk_penalty": round(risk_penalty, 4),
        "total": round(total, 4),
    }
    return (round(total, 4), components)


# Legacy: used by tests and any code still passing raw quotes.
_MISSING_SPREAD_PENALTY_BPS = 10000.0


def compute_opportunity_score(
    best_edge: float | None,
    poly_bid: float | None,
    poly_ask: float | None,
    kalshi_yes_bid: float | None,
    kalshi_yes_ask: float | None,
    similarity: float | None,
    poly_liq: float | None,
    opp_min_liquidity: float,
) -> tuple[float, dict[str, Any]]:
    """
    Legacy scoring: builds params and calls score_opportunity (0–100).
    Kept for tests that call this API; evaluate pipeline uses score_opportunity directly.
    """
    edge_slippage = float(best_edge) if best_edge is not None else 0.0
    poly_spread_bps = 0.0
    if poly_bid is not None and poly_ask is not None:
        poly_spread_bps = (poly_ask - poly_bid) * 10000.0
    kalshi_spread_bps = 0.0
    if kalshi_yes_bid is not None and kalshi_yes_ask is not None:
        kalshi_spread_bps = (kalshi_yes_ask - kalshi_yes_bid) * 10000.0
    spread_bps = poly_spread_bps + kalshi_spread_bps
    if (poly_bid is None or poly_ask is None) and (kalshi_yes_bid is None or kalshi_yes_ask is None):
        spread_bps = _MISSING_SPREAD_PENALTY_BPS
    elif poly_bid is None or poly_ask is None:
        spread_bps += _MISSING_SPREAD_PENALTY_BPS
    elif kalshi_yes_bid is None or kalshi_yes_ask is None:
        spread_bps += _MISSING_SPREAD_PENALTY_BPS
    liq_factor = 1.0
    if opp_min_liquidity and opp_min_liquidity > 0 and poly_liq is not None:
        liq_factor = min(1.0, float(poly_liq) / opp_min_liquidity)
    sim = max(0.0, min(1.0, float(similarity) if similarity is not None else 0.0))
    missing_side = (poly_bid is None or poly_ask is None or kalshi_yes_bid is None or kalshi_yes_ask is None)
    one_sided = missing_side  # or parser marks one-sided
    return score_opportunity(
        edge_slippage=edge_slippage,
        similarity=sim,
        liq_factor=liq_factor,
        spread_bps=spread_bps,
        risk_flags={"one_sided": one_sided, "stale": False, "missing_side": missing_side},
    )
