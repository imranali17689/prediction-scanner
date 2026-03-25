"""
Run report: single JSON artifact summarizing run metadata and counters.
Written only when --run-report PATH is provided. No business logic; uses in-memory data only.

Timestamps (started_at, finished_at): ISO8601 UTC, e.g. 2026-03-04T01:29:06.015Z.
"""
import json
import os
import tempfile
from collections import Counter
from typing import Any

from app.logging import get_logger

logger = get_logger(__name__)


def _opportunity_to_report_dict(o: Any) -> dict[str, Any]:
    """Convert Opportunity or dict to top_opportunities entry (no secrets)."""
    if hasattr(o, "to_report_dict"):
        return o.to_report_dict()
    if isinstance(o, dict):
        d = {
            "id": str(o.get("id", "")),
            "poly_market_id": str(o.get("poly_market_id", "")),
            "kalshi_market_id": str(o.get("kalshi_market_id", "")),
            "poly_price": float(o.get("poly_price", 0)),
            "kalshi_price": float(o.get("kalshi_price", 0)),
            "edge_raw": float(o.get("edge_raw", 0)),
            "edge_slippage": float(o.get("edge_slippage", 0)),
            "similarity": float(o.get("similarity", 0)),
            "trade_size": float(o.get("trade_size", 0)),
            "liquidity_score": float(o.get("liquidity_score", 0)),
            "score": float(o.get("score", 0)),
            "timestamp": float(o.get("timestamp", 0)),
            "confidence_tier": str(o.get("confidence_tier", "low")),
        }
        if o.get("score_components"):
            d["score_components"] = dict(o["score_components"])
        if o.get("confidence_details"):
            d["confidence_details"] = dict(o["confidence_details"])
        return d
    return {}


def build_run_report(
    *,
    run_id: str,
    mode: str,
    replay_source: str | None,
    log_level: str,
    json_logs: bool,
    started_at: str,
    finished_at: str,
    elapsed_seconds: float,
    counts: dict[str, int],
    accepted_records: list[dict],
    rejected_records: list[dict],
    top_opportunities: list[Any] | None = None,
) -> dict[str, Any]:
    """
    Build a deterministic report dict. Use counters and records already in memory.
    reason_counts: accepted by best_path (or ""), rejected by reason (or "").
    top_opportunities: list of Opportunity or dict; serialized to report (default []).
    """
    accepted_reasons: dict[str, int] = dict(Counter((r.get("best_path") or "") for r in accepted_records))
    rejected_reasons: dict[str, int] = dict(Counter((r.get("reason") or "") for r in rejected_records))
    top = (top_opportunities or [])[:10]
    report: dict[str, Any] = {
        "run_id": run_id,
        "mode": mode,
        "replay_source": replay_source,
        "log_level": log_level,
        "json_logs": json_logs,
        "started_at": started_at,
        "finished_at": finished_at,
        "elapsed_seconds": round(elapsed_seconds, 6),
        "counts": dict(counts),
        "reason_counts": {
            "accepted": accepted_reasons,
            "rejected": rejected_reasons,
        },
        "top_opportunities": [_opportunity_to_report_dict(x) for x in top],
    }
    return report


def write_run_report(path: str, report: dict[str, Any]) -> None:
    """
    Write report JSON to path. Atomic-ish: write to temp in same dir then rename.
    Log INFO on success; on failure log error and re-raise.
    """
    if not path:
        return
    dirpath = os.path.dirname(os.path.abspath(path))
    if dirpath and not os.path.isdir(dirpath):
        os.makedirs(dirpath, exist_ok=True)
        logger.info("Created output directory: %s", dirpath)
    fd, tmp = tempfile.mkstemp(dir=dirpath or ".", prefix=".run_report.", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
        logger.info("Wrote run report to %s", path)
    except Exception as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        logger.error("Failed to write run report to %s: %s", path, e)
        raise
