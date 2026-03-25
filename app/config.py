"""
Unified configuration: defaults, env overrides, CLI overrides.
Single source of truth for limits, thresholds, flags, and paths.
"""
import os
from dataclasses import dataclass, field
from typing import Any


def _env_int(key: str, default: int) -> int:
    v = os.environ.get(key)
    if v is None or v == "":
        return default
    try:
        return int(v)
    except ValueError:
        return default


def _env_float(key: str, default: float) -> float:
    v = os.environ.get(key)
    if v is None or v == "":
        return default
    try:
        return float(v)
    except ValueError:
        return default


def _env_bool(key: str, default: bool) -> bool:
    v = os.environ.get(key)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _env_str(key: str, default: str) -> str:
    v = os.environ.get(key)
    if v is None:
        return default
    return v.strip()


def _parse_allowed_topics(value: str | None) -> frozenset[str]:
    """Parse ALLOWED_TOPICS env: comma-separated list, e.g. 'geopolitics,politics'."""
    if not value or not value.strip():
        return frozenset({"geopolitics"})
    return frozenset(t.strip() for t in value.split(",") if t.strip())


@dataclass
class AppConfig:
    """Single config object: defaults, then env, then CLI."""

    # fetch limits
    poly_limit: int = 1000
    kalshi_fetch_limit: int = 300
    kalshi_fetch_limit_raw: int = 3000  # fetch this many before junk filter, then slice to kalshi_match_limit
    kalshi_top_n: int = 300
    kalshi_match_limit: int = 300
    loop_sleep_sec: int = 5

    # matching/eval thresholds
    match_similarity_min: float = 0.65
    edge_threshold: float = -1.0
    edge_threshold_synth: float = -1.0
    mid_min: float = 0.01
    mid_max: float = 0.99
    max_edge_candidates: int = 20
    opp_fee_assumption: float = 0.01
    opp_min_liquidity: float = 50.0

    # policies / flags
    disable_poly_overlap_filter: bool = True
    disable_kalshi_junk_filter: bool = False
    allowed_topics: frozenset[str] = field(default_factory=lambda: frozenset({"geopolitics"}))
    debug: bool = False
    opp_debug_max: int = 10
    opp_fetch_failed_debug_max: int = 5

    # output paths
    data_dir: str = "data"
    accepted_filename: str = "opps_accepted.jsonl"
    rejected_filename: str = "opps_rejected.jsonl"
    snapshots_dir: str = "data/snapshots"
    metrics_dir: str = "data/metrics"

    def accepted_path(self) -> str:
        return os.path.join(self.data_dir, self.accepted_filename)

    def rejected_path(self) -> str:
        return os.path.join(self.data_dir, self.rejected_filename)


def default_config() -> AppConfig:
    """Config with current hardcoded defaults (no env/CLI)."""
    return AppConfig()


def load_config_from_env(base: AppConfig | None = None) -> AppConfig:
    """Override base (or default) with env vars. Returns new AppConfig."""
    cfg = base if base is not None else default_config()
    return AppConfig(
        poly_limit=_env_int("POLY_LIMIT", cfg.poly_limit),
        kalshi_fetch_limit=_env_int("KALSHI_FETCH_LIMIT", cfg.kalshi_fetch_limit),
        kalshi_fetch_limit_raw=_env_int("KALSHI_FETCH_LIMIT_RAW", cfg.kalshi_fetch_limit_raw),
        kalshi_top_n=_env_int("KALSHI_TOP_N", cfg.kalshi_top_n),
        kalshi_match_limit=_env_int("KALSHI_MATCH_LIMIT", cfg.kalshi_match_limit),
        loop_sleep_sec=_env_int("LOOP_SLEEP_SEC", cfg.loop_sleep_sec),
        match_similarity_min=_env_float("MATCH_SIMILARITY_MIN", cfg.match_similarity_min),
        edge_threshold=_env_float("EDGE_THRESHOLD", cfg.edge_threshold),
        edge_threshold_synth=_env_float("EDGE_THRESHOLD_SYNTH", cfg.edge_threshold_synth),
        mid_min=_env_float("MID_MIN", cfg.mid_min),
        mid_max=_env_float("MID_MAX", cfg.mid_max),
        max_edge_candidates=_env_int("MAX_EDGE_CANDIDATES", cfg.max_edge_candidates),
        opp_fee_assumption=_env_float("OPP_FEE_ASSUMPTION", cfg.opp_fee_assumption),
        opp_min_liquidity=_env_float("OPP_MIN_LIQUIDITY", cfg.opp_min_liquidity),
        disable_poly_overlap_filter=_env_bool("DISABLE_POLY_OVERLAP_FILTER", cfg.disable_poly_overlap_filter),
        disable_kalshi_junk_filter=_env_bool("DISABLE_KALSHI_JUNK_FILTER", cfg.disable_kalshi_junk_filter),
        allowed_topics=_parse_allowed_topics(os.environ["ALLOWED_TOPICS"]) if "ALLOWED_TOPICS" in os.environ else cfg.allowed_topics,
        debug=_env_bool("DEBUG", cfg.debug),
        opp_debug_max=_env_int("OPP_DEBUG_MAX", cfg.opp_debug_max),
        opp_fetch_failed_debug_max=_env_int("OPP_FETCH_FAILED_DEBUG_MAX", cfg.opp_fetch_failed_debug_max),
        data_dir=_env_str("DATA_DIR", cfg.data_dir),
        accepted_filename=_env_str("ACCEPTED_FILENAME", cfg.accepted_filename),
        rejected_filename=_env_str("REJECTED_FILENAME", cfg.rejected_filename),
        snapshots_dir=_env_str("SNAPSHOTS_DIR", cfg.snapshots_dir),
        metrics_dir=_env_str("METRICS_DIR", cfg.metrics_dir),
    )


def apply_cli_overrides(cfg: AppConfig, args: Any) -> AppConfig:
    """Override cfg with CLI args (highest priority). Returns new AppConfig."""
    debug = getattr(args, "debug", None)
    km_limit = getattr(args, "kalshi_match_limit", None)
    disable_kj = getattr(args, "disable_kalshi_junk_filter", None)
    kalshi_match_limit = cfg.kalshi_match_limit
    if km_limit is not None:
        try:
            kalshi_match_limit = int(km_limit)
        except (ValueError, TypeError):
            pass
    disable_kalshi_junk_filter = cfg.disable_kalshi_junk_filter
    if disable_kj is not None:
        disable_kalshi_junk_filter = bool(disable_kj)
    if debug is None and km_limit is None and disable_kj is None:
        return cfg
    return AppConfig(
        poly_limit=cfg.poly_limit,
        kalshi_fetch_limit=cfg.kalshi_fetch_limit,
        kalshi_fetch_limit_raw=cfg.kalshi_fetch_limit_raw,
        kalshi_top_n=cfg.kalshi_top_n,
        kalshi_match_limit=kalshi_match_limit,
        loop_sleep_sec=cfg.loop_sleep_sec,
        match_similarity_min=cfg.match_similarity_min,
        edge_threshold=cfg.edge_threshold,
        edge_threshold_synth=cfg.edge_threshold_synth,
        mid_min=cfg.mid_min,
        mid_max=cfg.mid_max,
        max_edge_candidates=cfg.max_edge_candidates,
        opp_fee_assumption=cfg.opp_fee_assumption,
        opp_min_liquidity=cfg.opp_min_liquidity,
        disable_poly_overlap_filter=cfg.disable_poly_overlap_filter,
        disable_kalshi_junk_filter=disable_kalshi_junk_filter,
        allowed_topics=cfg.allowed_topics,
        debug=bool(debug),
        opp_debug_max=cfg.opp_debug_max,
        opp_fetch_failed_debug_max=cfg.opp_fetch_failed_debug_max,
        data_dir=cfg.data_dir,
        accepted_filename=cfg.accepted_filename,
        rejected_filename=cfg.rejected_filename,
        snapshots_dir=cfg.snapshots_dir,
        metrics_dir=cfg.metrics_dir,
    )
