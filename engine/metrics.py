"""
Metrics for a pipeline run: counts, rejection histogram, quote-status histogram, top-N edges.
Write JSON to --metrics-out.
"""
import json
import os
from collections import Counter
from typing import Any

from app.logging import get_logger

logger = get_logger(__name__)

# Decimal places for baseline stability (avoid float drift)
BASELINE_FLOAT_PRECISION = 6


def _round_if_float(x: Any, ndigits: int = BASELINE_FLOAT_PRECISION) -> Any:
    if x is None:
        return None
    if isinstance(x, (int, str, bool)):
        return x
    if isinstance(x, float):
        return round(x, ndigits)
    if isinstance(x, dict):
        return {k: _round_if_float(v, ndigits) for k, v in x.items()}
    if isinstance(x, list):
        return [_round_if_float(v, ndigits) for v in x]
    return x


def compute_metrics(
    *,
    total_candidates: int,
    evaluated_matches: int,
    accepted_records: list[dict],
    rejected_records: list[dict],
    opportunities: list[dict] | list[Any],
    run_stats: dict | None = None,
    timing_sec: float | None = None,
    top_n_edges: int = 10,
    quote_status_histogram_by_provider: dict[str, dict[str, int]] | None = None,
) -> dict[str, Any]:
    """
    Build metrics dict: total_candidates, evaluated_matches, accepted_count, rejected_count,
    rejection_reason_histogram, top_accepted_edges; optionally run_stats, timing_sec, quote_status_histogram_by_provider.
    opportunities: list of legacy dicts (question, edge, abs_edge, ...) or Opportunity objects.
    """
    accepted_count = len(accepted_records)
    rejected_count = len(rejected_records)
    rejection_histogram: dict[str, int] = dict(Counter(r.get("reason") for r in rejected_records if r.get("reason")))
    # Top-N accepted (legacy dicts sorted by abs_edge; Opportunity sorted by score)
    top_edges = []
    for o in opportunities[:top_n_edges]:
        if hasattr(o, "score"):
            top_edges.append({
                "question": "",
                "edge": getattr(o, "edge_slippage", None),
                "abs_edge": abs(getattr(o, "edge_slippage", 0) or 0),
                "quality": "",
                "liquidity": "",
                "synthetic": False,
            })
        else:
            top_edges.append({
                "question": (o.get("question") or "")[:120],
                "edge": o.get("edge"),
                "abs_edge": o.get("abs_edge"),
                "quality": o.get("quality"),
                "liquidity": o.get("liquidity"),
                "synthetic": o.get("synthetic"),
            })
    out: dict[str, Any] = {
        "total_candidates": total_candidates,
        "evaluated_matches": evaluated_matches,
        "accepted_count": accepted_count,
        "rejected_count": rejected_count,
        "rejection_reason_histogram": rejection_histogram,
        "quote_status_histogram_by_provider": quote_status_histogram_by_provider or {},
        "top_accepted_edges": top_edges,
    }
    if run_stats is not None:
        out["run_stats"] = run_stats
    if timing_sec is not None:
        out["timing_sec"] = timing_sec
    return out


def metrics_for_baseline(
    metrics: dict[str, Any],
    *,
    round_floats: bool = True,
    ndigits: int = BASELINE_FLOAT_PRECISION,
) -> dict[str, Any]:
    """
    Produce a stable metrics dict for golden baseline: same structure, rounded floats in top_accepted_edges.
    Omits run_stats and timing_sec so baselines are deterministic and environment-agnostic.
    Includes blocked_count when present in run_stats (for new fixtures); backwards compatible.
    """
    out: dict[str, Any] = {
        "total_candidates": metrics["total_candidates"],
        "evaluated_matches": metrics["evaluated_matches"],
        "accepted_count": metrics["accepted_count"],
        "rejected_count": metrics["rejected_count"],
        "rejection_reason_histogram": dict(metrics.get("rejection_reason_histogram", {})),
        "quote_status_histogram_by_provider": {
            k: dict(v) for k, v in (metrics.get("quote_status_histogram_by_provider") or {}).items()
        },
        "top_accepted_edges": list(metrics.get("top_accepted_edges", [])),
    }
    run_stats = metrics.get("run_stats")
    if isinstance(run_stats, dict) and "blocked_count" in run_stats:
        out["blocked_count"] = run_stats["blocked_count"]
    if round_floats:
        out["top_accepted_edges"] = _round_if_float(out["top_accepted_edges"], ndigits)
    return out


def write_metrics(path: str, metrics: dict[str, Any]) -> None:
    """Write metrics dict as JSON; create parent dirs if needed. On failure, log and raise."""
    if not path:
        return
    dirpath = os.path.dirname(os.path.abspath(path)) or "."
    if dirpath != "." and not os.path.isdir(dirpath):
        os.makedirs(dirpath, exist_ok=True)
        logger.info("Created output directory: %s", dirpath)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=2, ensure_ascii=False)
