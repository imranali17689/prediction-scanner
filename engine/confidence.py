"""
Rule-based confidence tier assignment for evaluated opportunities.
Uses score, similarity, liquidity, spread, and risk flags (not score alone).
"""
from typing import Any

# v1 thresholds
HIGH_SCORE = 70.0
HIGH_SIMILARITY = 0.85
HIGH_LIQ = 0.80
HIGH_SPREAD_BPS = 100.0

MEDIUM_SCORE = 45.0
MEDIUM_SIMILARITY = 0.72
MEDIUM_LIQ = 0.50
MEDIUM_SPREAD_BPS = 250.0


def assign_confidence_tier(
    score: float,
    similarity: float,
    liq_factor: float,
    spread_bps: float,
    risk_flags: dict[str, bool],
) -> tuple[str, dict[str, Any]]:
    """
    Assign confidence tier (high | medium | low) from normalized score and signals.

    HIGH: score >= 70, similarity >= 0.85, liq >= 0.80, spread_bps <= 100,
          no one_sided, no missing_side, no stale.
    MEDIUM: score >= 45, similarity >= 0.72, liq >= 0.50, spread_bps <= 250,
            at most one mild risk (one_sided or stale); missing_side must be False.
    LOW: everything else that is still evaluated.

    Returns:
        (confidence_tier, confidence_details) where details has keys:
        reasons, thresholds, inputs (compact for debugging).
    """
    one_sided = bool(risk_flags.get("one_sided", False))
    stale = bool(risk_flags.get("stale", False))
    missing_side = bool(risk_flags.get("missing_side", False))

    inputs = {
        "score": round(score, 4),
        "similarity": round(similarity, 4),
        "liq_factor": round(liq_factor, 4),
        "spread_bps": round(spread_bps, 4),
        "one_sided": one_sided,
        "stale": stale,
        "missing_side": missing_side,
    }
    thresholds = {
        "high": {"score": HIGH_SCORE, "similarity": HIGH_SIMILARITY, "liq_factor": HIGH_LIQ, "spread_bps_max": HIGH_SPREAD_BPS},
        "medium": {"score": MEDIUM_SCORE, "similarity": MEDIUM_SIMILARITY, "liq_factor": MEDIUM_LIQ, "spread_bps_max": MEDIUM_SPREAD_BPS},
    }
    reasons: list[str] = []

    # HIGH: all thresholds and no risk flags
    if (
        score >= HIGH_SCORE
        and similarity >= HIGH_SIMILARITY
        and liq_factor >= HIGH_LIQ
        and spread_bps <= HIGH_SPREAD_BPS
        and not one_sided
        and not missing_side
        and not stale
    ):
        tier = "high"
        reasons.append("all_high_thresholds")
        reasons.append("no_risk_flags")
        return (tier, {"reasons": reasons, "thresholds": thresholds, "inputs": inputs})

    # MEDIUM: medium thresholds; at most one mild risk (one_sided or stale); missing_side must be False
    mild_risk_count = (1 if one_sided else 0) + (1 if stale else 0)
    if missing_side:
        reasons.append("missing_side=True")
        tier = "low"
    elif (
        score >= MEDIUM_SCORE
        and similarity >= MEDIUM_SIMILARITY
        and liq_factor >= MEDIUM_LIQ
        and spread_bps <= MEDIUM_SPREAD_BPS
        and mild_risk_count <= 1
    ):
        tier = "medium"
        if score < HIGH_SCORE:
            reasons.append("score_below_high")
        if similarity < HIGH_SIMILARITY:
            reasons.append("similarity_below_high")
        if liq_factor < HIGH_LIQ:
            reasons.append("liq_below_high")
        if spread_bps > HIGH_SPREAD_BPS:
            reasons.append("spread_above_high")
        if one_sided:
            reasons.append("one_sided")
        if stale:
            reasons.append("stale")
        if not reasons:
            reasons.append("medium_thresholds_met")
    else:
        tier = "low"
        if score < MEDIUM_SCORE:
            reasons.append("score_below_medium")
        if similarity < MEDIUM_SIMILARITY:
            reasons.append("similarity_below_medium")
        if liq_factor < MEDIUM_LIQ:
            reasons.append("liq_below_medium")
        if spread_bps > MEDIUM_SPREAD_BPS:
            reasons.append("spread_above_medium")
        if mild_risk_count > 1:
            reasons.append("multiple_risk_flags")
        if not reasons:
            reasons.append("below_medium_thresholds")

    details = {"reasons": reasons, "thresholds": thresholds, "inputs": inputs}
    return (tier, details)
