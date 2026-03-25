#!/usr/bin/env python3
"""
Regenerate baseline metrics for golden replay tests.

Use this script when you intentionally change matching/evaluation behavior and
want to update the expected baselines. Do NOT run during CI; it overwrites
data/golden/*.metrics.json.

Usage:
  python scripts/generate_golden_metrics.py

Requires: data/golden/*.json snapshot files.
Writes:   data/golden/<name>.metrics.json for each <name>.json.
"""
import json
import os
import sys

# Run from project root
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.config import default_config
from engine.metrics import compute_metrics, metrics_for_baseline, write_metrics
from pipeline.replay import run_replay

GOLDEN_DIR = os.path.join(ROOT, "data", "golden")


def main() -> None:
    cfg = default_config()
    golden_dir = GOLDEN_DIR
    if not os.path.isdir(golden_dir):
        print("No data/golden directory found.", file=sys.stderr)
        sys.exit(1)
    snapshots = [f for f in os.listdir(golden_dir) if f.endswith(".json") and not f.endswith(".metrics.json")]
    if not snapshots:
        print("No snapshot JSON files in data/golden.", file=sys.stderr)
        sys.exit(1)
    for filename in sorted(snapshots):
        name = filename[:-5]
        snapshot_path = os.path.join(golden_dir, filename)
        baseline_path = os.path.join(golden_dir, f"{name}.metrics.json")
        print(f"Replay {name} -> {baseline_path}")
        result = run_replay(
            snapshot_path,
            allowed_topics=cfg.allowed_topics,
            match_similarity_min=cfg.match_similarity_min,
            max_edge_candidates=cfg.max_edge_candidates,
            edge_threshold=cfg.edge_threshold,
            edge_threshold_synth=cfg.edge_threshold_synth,
            opp_fee_assumption=cfg.opp_fee_assumption,
            opp_min_liquidity=cfg.opp_min_liquidity,
        )
        metrics = compute_metrics(
            total_candidates=len(result["match_result"]["matches"]),
            evaluated_matches=result["evaluated_matches"],
            accepted_records=result["accepted_records"],
            rejected_records=result["rejected_records"],
            opportunities=result["opportunities"],
            run_stats=result["run_stats"],
            timing_sec=result["timing_sec"],
            quote_status_histogram_by_provider=result.get("quote_status_histogram_by_provider"),
        )
        baseline = metrics_for_baseline(metrics)
        with open(baseline_path, "w", encoding="utf-8") as f:
            json.dump(baseline, f, indent=2, ensure_ascii=False)
        print(f"  Wrote {baseline_path}")
    print("Done. Run pytest -q to verify tests pass.")


if __name__ == "__main__":
    main()
