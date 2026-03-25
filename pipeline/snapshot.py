"""
Snapshot format for replay: provider-neutral markets + quotes (JSON).
Stored under data/snapshots/. Deterministic: stable sort by provider, market_id.
"""
import json
import os
from datetime import datetime, timezone
from typing import Any

from domain.models import Market, Quote
from domain.statuses import Provider, QuoteStatus


def _poly_market_id(raw: dict[str, Any]) -> str:
    """Stable id for Poly market (first clob token)."""
    clob = raw.get("clobTokenIds")
    if isinstance(clob, str) and clob.strip():
        try:
            clob = json.loads(clob)
        except Exception:
            return ""
    if not isinstance(clob, list) or len(clob) < 1:
        return ""
    return str(clob[0])


def _kalshi_market_id(raw: dict[str, Any]) -> str:
    """Stable id for Kalshi market (ticker)."""
    return (raw.get("market_ticker") or raw.get("ticker") or "").strip()


def market_id(provider: Provider, raw: dict[str, Any]) -> str:
    if provider == Provider.POLY:
        return _poly_market_id(raw)
    return _kalshi_market_id(raw)


def quote_to_dict(q: Quote | None) -> dict[str, Any] | None:
    if q is None:
        return None
    return {
        "bid": q.bid,
        "ask": q.ask,
        "mid": q.mid,
        "bid_sz": q.bid_sz,
        "ask_sz": q.ask_sz,
        "synthetic": q.synthetic,
        "source_fields_used": list(q.source_fields_used or []),
        "provider": str(q.provider) if q.provider is not None else None,
        "status": str(q.status) if q.status is not None else None,
        "no_bid": q.no_bid,
        "no_ask": q.no_ask,
    }


def quote_from_dict(d: dict[str, Any] | None) -> Quote | None:
    if d is None:
        return None
    provider = None
    if d.get("provider"):
        try:
            provider = Provider(d["provider"])
        except (ValueError, TypeError):
            pass
    status = None
    if d.get("status"):
        try:
            status = QuoteStatus(d["status"])
        except (ValueError, TypeError):
            pass
    return Quote(
        bid=d.get("bid"),
        ask=d.get("ask"),
        mid=d.get("mid"),
        bid_sz=d.get("bid_sz"),
        ask_sz=d.get("ask_sz"),
        synthetic=bool(d.get("synthetic", False)),
        source_fields_used=list(d.get("source_fields_used") or []),
        provider=provider,
        status=status,
        no_bid=d.get("no_bid"),
        no_ask=d.get("no_ask"),
    )


def _sort_markets_raw(provider: str, markets: list[dict]) -> list[dict]:
    """Stable sort by market_id for determinism."""
    try:
        prov = Provider(str(provider).lower())
    except (ValueError, TypeError):
        prov = Provider.POLY

    def key(m: dict) -> str:
        return market_id(prov, m)
    return sorted(markets, key=key)


def save_snapshot(
    path: str,
    run_id: str,
    markets_by_provider_raw: dict[str, list[dict]],
    quotes_by_key: dict[str, dict],
    *,
    timestamp_iso: str | None = None,
) -> None:
    """
    Write snapshot JSON. markets_by_provider_raw: {"POLY": [raw, ...], "KALSHI": [raw, ...]}.
    quotes_by_key: {"POLY:token_id": {"quote": quote_dict, "status": {...}}, ...}.
    """
    if timestamp_iso is None:
        timestamp_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    # Deterministic: sort markets by market_id per provider
    out = {
        "run_id": run_id,
        "timestamp_iso": timestamp_iso,
        "markets_by_provider": {
            p: _sort_markets_raw(p, m) for p, m in markets_by_provider_raw.items()
        },
        "quotes_by_key": quotes_by_key,
    }
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)


def load_snapshot(path: str) -> tuple[str, str, dict[Provider, list[Market]], dict[str, tuple[Quote | None, dict]]]:
    """
    Load snapshot. Returns (run_id, timestamp_iso, markets_by_provider, quotes_lookup).
    quotes_lookup key = "POLY:token_id" or "KALSHI:ticker", value = (Quote or None, status_dict).
    Markets sorted by market_id for determinism.
    """
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    run_id = data.get("run_id", "")
    timestamp_iso = data.get("timestamp_iso", "")
    markets_by_provider: dict[Provider, list[Market]] = {}
    for p, raw_list in data.get("markets_by_provider", {}).items():
        try:
            # StrEnum values are lowercase (e.g. POLY -> "poly")
            prov = Provider(str(p).lower()) if isinstance(p, str) else Provider(p)
        except (ValueError, TypeError):
            continue
        sorted_raw = _sort_markets_raw(p, raw_list)
        markets_by_provider[prov] = [Market(raw=r) for r in sorted_raw]
    quotes_lookup: dict[str, tuple[Quote | None, dict]] = {}
    for key, val in data.get("quotes_by_key", {}).items():
        if isinstance(val, dict):
            qd = val.get("quote")
            status = val.get("status") if isinstance(val.get("status"), dict) else {"status": val.get("status")}
            quotes_lookup[key] = (quote_from_dict(qd), status)
        else:
            quotes_lookup[key] = (None, {})
    return run_id, timestamp_iso, markets_by_provider, quotes_lookup
