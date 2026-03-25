"""
Runtime settings: single source of truth for threshold defaults.
Used by matching and evaluation; overridable via CLI (--min-similarity, etc.).
"""
import os
from dataclasses import dataclass
from typing import Any


# Defaults chosen to match current pipeline behavior (match_similarity_min=0.65, edge_threshold=-1.0,
# opp_min_liquidity=50, spread reject at 0.20).
DEFAULT_MIN_SIMILARITY = 0.65
DEFAULT_MIN_EDGE_BPS = -10000.0  # -1.0 decimal
DEFAULT_MIN_LIQUIDITY_USD = 50.0
DEFAULT_MAX_SPREAD_BPS = 2000.0  # 0.20 decimal
DEFAULT_ALERT_SCORE_THRESHOLD = 0.0
DEFAULT_STRATEGY = "pure_arb"
DEFAULT_EMBED_MODEL = "all-MiniLM-L6-v2"
DEFAULT_TEXT_WEIGHT = 0.5
DEFAULT_EMBED_WEIGHT = 0.5
# Trade sizing for liquidity-adjusted edge (units = contracts; Poly and Kalshi use contract size)
DEFAULT_TRADE_SIZES: tuple[float, ...] = (25.0, 50.0, 100.0)
DEFAULT_MAX_SLIPPAGE_BPS = 200
DEFAULT_MATCH_TOPK = 200


@dataclass
class Settings:
    """Runtime threshold and strategy settings. Defaults match current pipeline behavior."""

    min_similarity: float = DEFAULT_MIN_SIMILARITY
    min_edge_bps: float = DEFAULT_MIN_EDGE_BPS
    min_liquidity_usd: float = DEFAULT_MIN_LIQUIDITY_USD
    max_spread_bps: float = DEFAULT_MAX_SPREAD_BPS
    alert_score_threshold: float = DEFAULT_ALERT_SCORE_THRESHOLD
    strategy: str = DEFAULT_STRATEGY
    # Optional semantic similarity (embeddings)
    use_embeddings: bool = False
    embed_model: str = DEFAULT_EMBED_MODEL
    text_weight: float = DEFAULT_TEXT_WEIGHT
    embed_weight: float = DEFAULT_EMBED_WEIGHT
    # Blocking rules (year/entity/question-type)
    enable_blocking: bool = True
    # Alerts (Discord webhook; optional)
    discord_webhook_url: str | None = None
    # Liquidity-adjusted edge: trade sizes (contracts) and max slippage (bps)
    trade_sizes: tuple[float, ...] = DEFAULT_TRADE_SIZES
    max_slippage_bps: int = DEFAULT_MAX_SLIPPAGE_BPS
    # Normalized 0–100 score: only accept/alert if score >= min_score (candidates still in top list)
    min_score: float = 0.0
    # Match phase: two-stage recall top-K per poly; optional debug report path
    match_topk: int = DEFAULT_MATCH_TOPK
    match_debug_path: str | None = None

    def edge_threshold_decimal(self) -> float:
        """Edge threshold as decimal (e.g. -1.0)."""
        return self.min_edge_bps / 10000.0

    def max_spread_decimal(self) -> float:
        """Max spread as decimal (e.g. 0.20)."""
        return self.max_spread_bps / 10000.0


def default_settings() -> Settings:
    """Return Settings with canonical defaults (no env/CLI)."""
    return Settings()


def apply_settings_cli(settings: Settings, args: Any) -> Settings:
    """
    Override settings with CLI args when provided. Only overrides if the arg is not None.
    """
    out = Settings(
        min_similarity=settings.min_similarity,
        min_edge_bps=settings.min_edge_bps,
        min_liquidity_usd=settings.min_liquidity_usd,
        max_spread_bps=settings.max_spread_bps,
        alert_score_threshold=settings.alert_score_threshold,
        strategy=settings.strategy,
        use_embeddings=settings.use_embeddings,
        embed_model=settings.embed_model,
        text_weight=settings.text_weight,
        embed_weight=settings.embed_weight,
        enable_blocking=settings.enable_blocking,
        discord_webhook_url=settings.discord_webhook_url,
        trade_sizes=settings.trade_sizes,
        max_slippage_bps=settings.max_slippage_bps,
        min_score=settings.min_score,
        match_topk=settings.match_topk,
        match_debug_path=settings.match_debug_path,
    )
    v = getattr(args, "match_debug", None)
    if v is not None and isinstance(v, str) and v.strip():
        out.match_debug_path = v.strip()
    v = getattr(args, "match_topk", None)
    if v is not None:
        try:
            out.match_topk = int(v)
        except (ValueError, TypeError):
            pass
    v = getattr(args, "min_score", None)
    if v is not None:
        try:
            out.min_score = float(v)
        except (ValueError, TypeError):
            pass
    v = getattr(args, "trade_sizes", None)
    if v is not None and isinstance(v, str):
        try:
            out.trade_sizes = tuple(float(x.strip()) for x in v.split(",") if x.strip())
        except ValueError:
            pass
    v = getattr(args, "max_slippage_bps", None)
    if v is not None:
        try:
            out.max_slippage_bps = int(v)
        except (ValueError, TypeError):
            pass
    v = getattr(args, "discord_webhook", None)
    if v is not None and isinstance(v, str):
        out.discord_webhook_url = v.strip() or None
    elif not out.discord_webhook_url:
        # Only DISCORD_WEBHOOK_URL is read; no other env names (e.g. WEBHOOK_URL, DISCORD_WEBHOOK) are used.
        env_url = (os.getenv("DISCORD_WEBHOOK_URL") or "").strip()
        out.discord_webhook_url = env_url or None
    v = getattr(args, "min_similarity", None)
    if v is not None:
        out.min_similarity = float(v)
    v = getattr(args, "min_edge_bps", None)
    if v is not None:
        out.min_edge_bps = float(v)
    v = getattr(args, "min_liquidity_usd", None)
    if v is not None:
        out.min_liquidity_usd = float(v)
    v = getattr(args, "max_spread_bps", None)
    if v is not None:
        out.max_spread_bps = float(v)
    v = getattr(args, "alert_score_threshold", None)
    if v is not None:
        out.alert_score_threshold = float(v)
    v = getattr(args, "strategy", None)
    if v is not None and isinstance(v, str):
        out.strategy = v
    v = getattr(args, "use_embeddings", None)
    if v is not None:
        out.use_embeddings = bool(v)
    v = getattr(args, "embed_model", None)
    if v is not None and isinstance(v, str):
        out.embed_model = v
    v = getattr(args, "text_weight", None)
    if v is not None:
        out.text_weight = float(v)
    v = getattr(args, "embed_weight", None)
    if v is not None:
        out.embed_weight = float(v)
    v = getattr(args, "disable_blocking", None)
    if v is not None:
        out.enable_blocking = not bool(v)
    return out
