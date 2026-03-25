"""
Evaluate phase: orderbook fetch per match candidate (via ProviderClients or legacy), edge computation, accept/reject.
Returns opportunities + accepted_records + rejected_records + stats; no persistence (caller uses persist).
"""
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from app.logging import get_logger
from connectors.kalshi import (
    get_orderbook_id_from_market,
    get_kalshi_best_quotes,
    fetch_kalshi_orderbook,
    reset_kalshi_book_debug_count,
    BASE_URL,
)
from connectors.polymarket import get_orderbook as poly_orderbook
from connectors.polymarket_client import get_polymarket_best_quotes
from domain import Provider, QuoteStatus, map_provider_status
from domain.models import Market, Opportunity

from pipeline.match import is_plausible_match
from engine.scoring import score_opportunity
from engine.confidence import assign_confidence_tier
from engine.slippage import effective_yes_buy_price, effective_yes_sell_price
from utils.normalize import polymarket_best_bid_ask, polymarket_bid_ask_levels

# Defaults (same as main); caller can override via kwargs
MID_MIN, MID_MAX = 0.01, 0.99
OPP_FEE_ASSUMPTION = 0.01
OPP_MIN_LIQUIDITY = 50

_log = get_logger(__name__)


def _float_or_none(x) -> float | None:
    if x is None:
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _poly_token_id(poly_market) -> str | None:
    """Get first (YES) clob token ID from a Gamma market."""
    clob = poly_market.get("clobTokenIds")
    if isinstance(clob, str) and clob.strip():
        try:
            clob = json.loads(clob)
        except Exception:
            return None
    if not isinstance(clob, list) or len(clob) < 1:
        return None
    return str(clob[0])


def _skip_debug_print(
    question=None,
    reason=None,
    poly_bid=None,
    poly_ask=None,
    kalshi_yes_bid=None,
    kalshi_yes_ask=None,
    poly_spread=None,
    mid_filter=None,
    synthetic=None,
) -> None:
    _log.debug(
        "[SKIP DEBUG] question=%s reason=%s poly_bid=%s poly_ask=%s kalshi_yes_bid=%s kalshi_yes_ask=%s poly_spread=%s mid_filter=%s synthetic=%s",
        question, reason, poly_bid, poly_ask, kalshi_yes_bid, kalshi_yes_ask, poly_spread, mid_filter, synthetic,
    )


def _opp_reject_debug_print(out: dict, threshold=None, fee_per_side=None, question: str = "") -> None:
    if out.get("accepted"):
        return
    fee = fee_per_side if fee_per_side is not None else OPP_FEE_ASSUMPTION
    be = out.get("best_edge")
    fee_adj = (be - 2 * fee) if (be is not None and fee is not None) else None
    pb = out.get("poly_bid")
    pa = out.get("poly_ask")
    poly_spread = (pa - pb) if (pb is not None and pa is not None) else None
    q = out.get("question") or question
    _log.debug(
        "[OPP REJECT DEBUG] question=%s reason=%s detail=%s best_edge=%s best_path=%s threshold=%s fee_per_side=%s fee_adjusted_edge=%s poly_bid=%s poly_ask=%s poly_spread=%s kalshi_yes_bid=%s kalshi_yes_ask=%s kalshi_synthetic=%s source_fields_used=%s",
        q, out.get("reject_reason"), out.get("reject_detail"), be, out.get("best_path"), threshold, fee, fee_adj,
        pb, pa, poly_spread, out.get("kalshi_yes_bid"), out.get("kalshi_yes_ask"), out.get("synthetic", False), out.get("source_fields_used") or [],
    )


def build_opportunity_record(
    question: str,
    poly_bid: float | None,
    poly_ask: float | None,
    poly_bid_sz: float | None,
    poly_ask_sz: float | None,
    kalshi_quote: dict | None,
    decision: dict,
    threshold: float,
    fee_per_side: float,
    *,
    kalshi_ticker: str | None = None,
    poly_token_id: str | None = None,
) -> dict:
    ts_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    best_edge = _float_or_none(decision.get("best_edge"))
    fee_adj = (best_edge - 2 * fee_per_side) if best_edge is not None else None
    poly_spread = None
    if poly_bid is not None and poly_ask is not None:
        poly_spread = float(poly_ask - poly_bid)
    kq = kalshi_quote or {}
    kalshi_synthesized = kq.get("synthesized_fields")
    if isinstance(kalshi_synthesized, dict):
        kalshi_synthesized = list(kalshi_synthesized) if kalshi_synthesized else []
    elif not isinstance(kalshi_synthesized, list):
        kalshi_synthesized = []
    record = {
        "ts_iso": ts_iso,
        "question": question or None,
        "best_path": decision.get("best_path"),
        "best_edge": best_edge,
        "fee_per_side": _float_or_none(fee_per_side),
        "fee_adjusted_edge": _float_or_none(fee_adj),
        "threshold": _float_or_none(threshold),
        "poly_bid": _float_or_none(poly_bid),
        "poly_ask": _float_or_none(poly_ask),
        "poly_spread": _float_or_none(poly_spread),
        "poly_bid_sz": _float_or_none(poly_bid_sz),
        "poly_ask_sz": _float_or_none(poly_ask_sz),
        "kalshi_yes_bid": _float_or_none(kq.get("yes_bid")),
        "kalshi_yes_ask": _float_or_none(kq.get("yes_ask")),
        "kalshi_yes_mid": _float_or_none(kq.get("yes_mid")),
        "kalshi_synthetic": bool(kq.get("synthetic", False)),
        "kalshi_source_fields_used": list(kq.get("source_fields_used") or []),
        "kalshi_synthesized_fields": kalshi_synthesized,
        "quality": decision.get("quality"),
        "liquidity": decision.get("liquidity") or None,
        "abs_edge": _float_or_none(abs(best_edge) if best_edge is not None else None),
        "kalshi_ticker": kalshi_ticker,
        "poly_token_id": poly_token_id,
        "trade_size": _float_or_none(decision.get("trade_size")),
        "poly_effective_price": _float_or_none(decision.get("poly_effective_price")),
        "kalshi_effective_price": _float_or_none(decision.get("kalshi_effective_price")),
        "edge_effective": _float_or_none(decision.get("edge_effective")),
        "slippage_bps": _float_or_none(decision.get("slippage_bps")),
        "depth_ok": bool(decision.get("depth_ok", False)),
        "confidence_tier": decision.get("confidence_tier"),
        "confidence_details": decision.get("confidence_details"),
    }
    return record


# Required quote sides for the two paths we use (YES side only). Both paths need all four to compute edge.
_REQUIRED_SIDES_FOR_EDGE = ("poly_bid", "poly_ask", "kalshi_yes_bid", "kalshi_yes_ask")


def _debug_opp_decision(
    poly_bid: float | None,
    poly_ask: float | None,
    poly_mid: float | None,
    poly_liq: float,
    kalshi_q: dict | None,
    threshold: float,
    synthetic: bool,
    question: str = "",
    kalshi_ticker: str = "",
    source_fields_used: list | None = None,
    *,
    mid_min: float = MID_MIN,
    mid_max: float = MID_MAX,
    opp_fee_assumption: float = OPP_FEE_ASSUMPTION,
    opp_min_liquidity: float = OPP_MIN_LIQUIDITY,
    max_spread_pct: float = 0.20,
) -> dict:
    out = {
        "poly_bid": poly_bid,
        "poly_ask": poly_ask,
        "poly_mid": poly_mid,
        "poly_liq": poly_liq,
        "kalshi_yes_bid": None,
        "kalshi_yes_ask": None,
        "kalshi_no_bid": None,
        "kalshi_no_ask": None,
        "edge_buy_poly_sell_kalshi": None,
        "edge_sell_poly_buy_kalshi": None,
        "best_edge": None,
        "best_path": None,
        "reject_reason": None,
        "reject_detail": "",
        "accepted": False,
    }
    if kalshi_q:
        out["kalshi_yes_bid"] = kalshi_q.get("yes_bid")
        out["kalshi_yes_ask"] = kalshi_q.get("yes_ask")
        out["kalshi_no_bid"] = kalshi_q.get("no_bid")
        out["kalshi_no_ask"] = kalshi_q.get("no_ask")
    kalshi_yes_mid = kalshi_q.get("yes_mid") if kalshi_q else None

    # --- (1) Liquidity: missing required sides -> illiquid (before spread/depth/edge) ---
    # Both paths need poly_bid, poly_ask, kalshi_yes_bid, kalshi_yes_ask.
    if poly_bid is None or poly_ask is None or out["kalshi_yes_bid"] is None or out["kalshi_yes_ask"] is None:
        missing = []
        if poly_bid is None:
            missing.append("poly_bid")
        if poly_ask is None:
            missing.append("poly_ask")
        if out["kalshi_yes_bid"] is None:
            missing.append("kalshi_yes_bid")
        if out["kalshi_yes_ask"] is None:
            missing.append("kalshi_yes_ask")
        out["reject_reason"] = "illiquid"
        # One-sided Kalshi pattern: only Kalshi sides missing
        if (out["kalshi_yes_bid"] is None or out["kalshi_yes_ask"] is None) and (poly_bid is not None or poly_ask is not None):
            out["reject_detail"] = "one_sided_orderbook"
            out["reject_provider"] = "kalshi"
        else:
            out["reject_detail"] = "missing_side:%s" % (missing[0] if missing else "unknown")
            out["reject_provider"] = "polymarket" if (poly_bid is None or poly_ask is None) else "kalshi"
        _opp_reject_debug_print(out, threshold=threshold, fee_per_side=opp_fee_assumption, question=question)
        return out

    # --- (2) Liquidity: spread check (before edge) ---
    poly_spread = (poly_ask - poly_bid) if (poly_bid is not None and poly_ask is not None) else None
    kalshi_yes_spread = (out["kalshi_yes_ask"] - out["kalshi_yes_bid"]) if (out["kalshi_yes_bid"] is not None and out["kalshi_yes_ask"] is not None) else None
    if poly_spread is not None and poly_spread > max_spread_pct:
        out["reject_reason"] = "illiquid"
        out["reject_detail"] = "spread_too_wide"
        out["reject_provider"] = "polymarket"
        _opp_reject_debug_print(out, threshold=threshold, fee_per_side=opp_fee_assumption, question=question)
        return out
    if kalshi_yes_spread is not None and kalshi_yes_spread > max_spread_pct:
        out["reject_reason"] = "illiquid"
        out["reject_detail"] = "spread_too_wide"
        out["reject_provider"] = "kalshi"
        _opp_reject_debug_print(out, threshold=threshold, fee_per_side=opp_fee_assumption, question=question)
        return out

    # --- (3) Liquidity: depth check ---
    # min_liquidity_usd (Settings) is used as minimum size threshold; when USD is not available we use it as min contract size (see README).
    # When poly_liq is None (e.g. replay with no raw book), skip depth check.
    if poly_liq is not None and poly_liq >= 0 and poly_liq < opp_min_liquidity:
        out["reject_reason"] = "illiquid"
        out["reject_detail"] = "low_depth"
        out["reject_provider"] = "polymarket"
        _opp_reject_debug_print(out, threshold=threshold, fee_per_side=opp_fee_assumption, question=question)
        return out

    # --- Mid bounds (after liquidity checks) ---
    if poly_mid is not None and (poly_mid < mid_min or poly_mid > mid_max):
        out["reject_reason"] = "bad_mid"
        out["reject_detail"] = "poly_mid=%.3f not in [%.2f, %.2f]" % (poly_mid, mid_min, mid_max)
        _opp_reject_debug_print(out, threshold=threshold, fee_per_side=opp_fee_assumption, question=question)
        return out
    if kalshi_yes_mid is not None and (kalshi_yes_mid < mid_min or kalshi_yes_mid > mid_max):
        out["reject_reason"] = "bad_mid"
        out["reject_detail"] = "kalshi_yes_mid=%.3f not in [%.2f, %.2f]" % (kalshi_yes_mid, mid_min, mid_max)
        _opp_reject_debug_print(out, threshold=threshold, fee_per_side=opp_fee_assumption, question=question)
        return out

    # --- (4) Edge computation and accept/reject ---
    edge_buy_poly_sell_kalshi = out["kalshi_yes_bid"] - poly_ask
    edge_sell_poly_buy_kalshi = poly_bid - out["kalshi_yes_ask"]
    out["edge_buy_poly_sell_kalshi"] = edge_buy_poly_sell_kalshi
    out["edge_sell_poly_buy_kalshi"] = edge_sell_poly_buy_kalshi
    best_edge = max(edge_buy_poly_sell_kalshi, edge_sell_poly_buy_kalshi)
    best_path = "BUY_POLY_YES_SELL_KALSHI_YES" if edge_buy_poly_sell_kalshi >= edge_sell_poly_buy_kalshi else "SELL_POLY_YES_BUY_KALSHI_YES"
    out["best_edge"] = best_edge
    out["best_path"] = best_path
    if best_edge < threshold:
        out["reject_reason"] = "edge_below_threshold"
        out["reject_detail"] = "threshold=%.3f best_edge=%.3f" % (threshold, best_edge)
        _opp_reject_debug_print(out, threshold=threshold, fee_per_side=opp_fee_assumption, question=question)
        return out
    if best_edge - 2 * opp_fee_assumption < 0:
        out["reject_reason"] = "fee_adjusted_negative"
        out["reject_detail"] = "best_edge=%.3f fee_per_side=%.3f net=%.3f" % (best_edge, opp_fee_assumption, best_edge - 2 * opp_fee_assumption)
        _opp_reject_debug_print(out, threshold=threshold, fee_per_side=opp_fee_assumption, question=question)
        return out
    out["accepted"] = True
    out["reject_reason"] = None
    out["reject_detail"] = ""
    out["question"] = question
    out["edge"] = best_edge
    out["quality"] = "one_sided_synthetic" if synthetic else "real_two_sided"
    out["liquidity"] = ""
    out["source_fields_used"] = source_fields_used or []
    out["synthetic"] = synthetic
    out["kalshi_yes_mid"] = kalshi_yes_mid
    return out


def _apply_effective_prices(
    decision: dict,
    poly_book: dict | None,
    kalshi_ob: dict | None,
    trade_sizes: list[float],
    max_slippage_bps: int,
    threshold: float,
    fee: float,
) -> None:
    """
    When depth is available, compute effective prices at each trade_size, pick best, set decision fields
    (trade_size, poly_effective_price, kalshi_effective_price, edge_effective, slippage_bps, depth_ok)
    and overwrite best_edge with edge_effective. Re-apply accept/reject using edge_effective.
    If depth missing or no valid trade_size, set depth_ok=False, slippage_bps=None; leave best_edge as-is.
    """
    decision.setdefault("trade_size", None)
    decision.setdefault("poly_effective_price", None)
    decision.setdefault("kalshi_effective_price", None)
    decision.setdefault("edge_effective", None)
    decision.setdefault("slippage_bps", None)
    decision.setdefault("depth_ok", False)
    if not trade_sizes or (not poly_book and not (kalshi_ob and isinstance(kalshi_ob, dict))):
        return
    best_path = decision.get("best_path")
    best_edge_top = decision.get("best_edge")
    if best_path not in ("BUY_POLY_YES_SELL_KALSHI_YES", "SELL_POLY_YES_BUY_KALSHI_YES"):
        return
    poly_bids, poly_asks = polymarket_bid_ask_levels(poly_book) if poly_book else ([], [])
    poly_ob = {"yes_bids_levels": poly_bids, "yes_asks_levels": poly_asks} if (poly_bids or poly_asks) else None
    kalshi_ob = kalshi_ob if isinstance(kalshi_ob, dict) else None
    best_fee_adj = None
    best_candidate = None
    for sz in trade_sizes:
        if sz <= 0:
            continue
        if best_path == "SELL_POLY_YES_BUY_KALSHI_YES":
            poly_eff = effective_yes_sell_price(poly_ob, sz) if poly_ob else None
            kalshi_eff = effective_yes_buy_price(kalshi_ob, sz) if kalshi_ob else None
            edge_eff = (poly_eff - kalshi_eff) if (poly_eff is not None and kalshi_eff is not None) else None
        else:
            poly_eff = effective_yes_buy_price(poly_ob, sz) if poly_ob else None
            kalshi_eff = effective_yes_sell_price(kalshi_ob, sz) if kalshi_ob else None
            edge_eff = (kalshi_eff - poly_eff) if (poly_eff is not None and kalshi_eff is not None) else None
        if edge_eff is None:
            continue
        fee_adj = edge_eff - 2 * fee
        slippage_bps = (best_edge_top - edge_eff) * 10000.0 if best_edge_top is not None else None
        if slippage_bps is not None and slippage_bps > max_slippage_bps:
            continue
        if best_fee_adj is None or fee_adj > best_fee_adj:
            best_fee_adj = fee_adj
            best_candidate = (sz, poly_eff, kalshi_eff, edge_eff, slippage_bps)
    if best_candidate is None:
        decision["depth_ok"] = False
        decision["slippage_bps"] = None
        return
    sz, poly_eff, kalshi_eff, edge_eff, slippage_bps = best_candidate
    decision["trade_size"] = sz
    decision["poly_effective_price"] = poly_eff
    decision["kalshi_effective_price"] = kalshi_eff
    decision["edge_effective"] = edge_eff
    decision["slippage_bps"] = round(slippage_bps, 2) if slippage_bps is not None else None
    decision["depth_ok"] = True
    decision["best_edge"] = edge_eff
    if edge_eff < threshold:
        decision["accepted"] = False
        decision["reject_reason"] = "edge_below_threshold"
        decision["reject_detail"] = "threshold=%.3f edge_effective=%.3f" % (threshold, edge_eff)
        _opp_reject_debug_print(decision, threshold=threshold, fee_per_side=fee, question=decision.get("question", ""))
    elif edge_eff - 2 * fee < 0:
        decision["accepted"] = False
        decision["reject_reason"] = "fee_adjusted_negative"
        decision["reject_detail"] = "edge_effective=%.3f fee_per_side=%.3f net=%.3f" % (edge_eff, fee, edge_eff - 2 * fee)
        _opp_reject_debug_print(decision, threshold=threshold, fee_per_side=fee, question=decision.get("question", ""))


def _build_explain_trace(
    *,
    poly_market_id: str | None,
    kalshi_ticker: str | None,
    poly_title: str | None,
    kalshi_title: str | None,
    similarity: float | None,
    decision: dict,
    topic: str | None = None,
) -> dict:
    """Build a single trace dict for EXPLAIN log (only already-available fields)."""
    acc = decision.get("accepted", False)
    metrics = {}
    for k in ("poly_bid", "poly_ask", "kalshi_yes_bid", "kalshi_yes_ask", "kalshi_no_bid", "kalshi_no_ask",
              "edge_buy_poly_sell_kalshi", "edge_sell_poly_buy_kalshi", "best_edge", "best_path",
              "kalshi_yes_mid", "poly_mid", "poly_liq", "synthetic", "source_fields_used",
              "trade_size", "poly_effective_price", "kalshi_effective_price", "edge_effective", "slippage_bps", "depth_ok"):
        if k in decision and decision[k] is not None:
            metrics[k] = decision[k]
    trace = {
        "poly_market_id": poly_market_id,
        "kalshi_ticker": kalshi_ticker,
        "poly_title": poly_title[:80] if poly_title else None,
        "kalshi_title": kalshi_title[:80] if kalshi_title else None,
        "similarity": _float_or_none(similarity),
        "decision": "accept" if acc else "reject",
        "reason": decision.get("reject_reason"),
        "detail": (decision.get("reject_detail") or "").strip() or None,
        "metrics": metrics,
    }
    if "score" in decision and decision["score"] is not None:
        trace["score"] = decision["score"]
    if "score_components" in decision and decision["score_components"]:
        trace["score_components"] = decision["score_components"]
    if "confidence_tier" in decision and decision["confidence_tier"] is not None:
        trace["confidence_tier"] = decision["confidence_tier"]
    if topic is not None:
        trace["topic"] = topic
    return trace


def evaluate_candidates(
    matches: list,
    poly_markets: list,
    kalshi_markets: list,
    *,
    clients_by_provider: dict[Provider, Any] | None = None,
    max_edge_candidates: int = 20,
    edge_threshold: float = -1.0,
    edge_threshold_synth: float = -1.0,
    mid_min: float = MID_MIN,
    mid_max: float = MID_MAX,
    opp_fee_assumption: float = OPP_FEE_ASSUMPTION,
    opp_min_liquidity: float = OPP_MIN_LIQUIDITY,
    opp_fetch_failed_debug_max: int = 5,
    match_similarity_min: float = 0.65,
    max_spread_pct: float = 0.20,
    trade_sizes: list[float] | None = None,
    max_slippage_bps: int = 200,
    min_score: float = 0.0,
    debug: bool = False,
    explain: bool = False,
) -> dict:
    """
    For each match candidate (up to max_edge_candidates): plausibility, fetch orderbooks, edge decision.
    Returns dict: opportunities, accepted_records, rejected_records, evaluated_matches, skipped_bad_match,
    kept_opps_real, kept_opps_synth, debug_candidates.
    All existing prints (SKIP DEBUG, OPP DEBUG, OPP REJECT, OPP ACCEPT) are preserved inside this function.
    """
    if trade_sizes is None or len(trade_sizes) == 0:
        trade_sizes = [25.0, 50.0, 100.0]
    opportunities: list[Opportunity] = []
    opportunities_legacy: list[dict] = []
    accepted_records = []
    rejected_records = []
    evaluated_matches = 0
    skipped_bad_match = 0
    kept_opps_real = 0
    kept_opps_synth = 0
    debug_candidates = []
    scored_candidates: list[dict[str, Any]] = []
    kalshi_try_debug_count = 0
    reset_kalshi_book_debug_count()

    for m in matches[:max_edge_candidates]:
        pm = m.get("poly_market")
        km = m.get("kalshi_market")
        if not pm or not km:
            _q = m.get("poly_question") or (pm.get("question") or pm.get("title") or "").strip() if pm else ""
            if not _q and km:
                _q = (km.get("title") or "").strip()
            _skip_debug_print(question=_q or "", reason="no_pm_or_km")
            continue
        poly_question = (pm.get("question") or pm.get("title") or "").strip()
        kalshi_question = (m.get("kalshi_question") or (km.get("title") or "").strip())
        kalshi_raw_title = (km.get("raw_title") or "").strip()
        similarity = m.get("match_score") or m.get("similarity_total")
        topic = m.get("poly_topic") or m.get("kalshi_topic")
        if not is_plausible_match(
            poly_question, kalshi_question, similarity or 0,
            kalshi_raw_title=kalshi_raw_title, topic=topic, match_similarity_min=match_similarity_min,
        ):
            skipped_bad_match += 1
            if debug:
                _log.debug("[MATCH SKIP] similarity=%.2f poly=%s kalshi=%s", similarity or 0, (poly_question or "")[:50], (kalshi_question or "")[:50])
            continue
        evaluated_matches += 1
        ticker = get_orderbook_id_from_market(km)
        token_id = _poly_token_id(pm)
        kalshi_fetch_status: dict = {}
        poly_fetch_status = None
        poly_book = None
        kalshi_ob = None
        bid, ask, bid_sz, ask_sz = None, None, None, None
        kalshi_q = None
        has_yes_both = False
        has_no_both = False

        if clients_by_provider:
            poly_quote, poly_status = clients_by_provider[Provider.POLY].fetch_quote(Market(raw=pm))
            if ticker and debug and kalshi_try_debug_count < opp_fetch_failed_debug_max:
                try_url = "%s/markets/%s/orderbook" % (BASE_URL, ticker) if BASE_URL else "n/a"
                _log.debug("[KALSHI BOOK TRY] ticker=%s url=%s", ticker, try_url)
                kalshi_try_debug_count += 1
            kalshi_quote, kalshi_status = clients_by_provider[Provider.KALSHI].fetch_quote(Market(raw=km))
            poly_fetch_status = None if poly_quote else poly_status.get("status", "poly_fetch_failed")
            kalshi_fetch_status = dict(kalshi_status)
            poly_book = (poly_quote or {}).get("raw") if poly_quote else None
            kalshi_ob = (kalshi_quote or {}).get("raw") if kalshi_quote else None
            if not poly_quote or not kalshi_quote:
                _pb = (poly_quote or {}).get("yes_bid") if poly_quote else None
                _pa = (poly_quote or {}).get("yes_ask") if poly_quote else None
                _sp = (_pa - _pb) if (_pb is not None and _pa is not None) else None
                _skip_debug_print(
                    question=poly_question, reason="fetch_failed",
                    poly_bid=_pb, poly_ask=_pa,
                    kalshi_yes_bid=(kalshi_quote or {}).get("yes_bid") if kalshi_quote else None,
                    kalshi_yes_ask=(kalshi_quote or {}).get("yes_ask") if kalshi_quote else None,
                    poly_spread=_sp, mid_filter=False,
                    synthetic=(kalshi_quote or {}).get("synthetic") if kalshi_quote else None,
                )
                if debug:
                    _log.debug("[OPP DEBUG] kalshi_fetch_status=%s poly_fetch_status=%s kalshi_ob=%s poly_book=%s",
                        kalshi_fetch_status, poly_fetch_status, "ok" if kalshi_quote else "None", "ok" if poly_quote else "None")
                    if kalshi_quote is None:
                        kalshi_status_s = kalshi_fetch_status.get("status") or "kalshi_fetch_failed"
                        if map_provider_status(Provider.KALSHI, kalshi_fetch_status.get("status")) == QuoteStatus.PARSE_ERROR:
                            kalshi_status_s = "kalshi_parse_failed"
                        detail = "missing_book;kalshi:%s;%s" % (kalshi_status_s, ticker or "(none)")
                    elif poly_quote is None:
                        detail = "missing_book;%s;%s" % (poly_fetch_status or "poly_no_token", ticker or "(none)")
                    else:
                        detail = "missing_book;%s" % (ticker or "(none)")
                    _log.debug("[OPP REJECT] kalshi_id=%s poly=%s best_edge=n/a path=n/a reason=fetch_failed detail=%s",
                        ticker or "(none)", (poly_question or "(none)")[:50], detail)
                continue
            if (poly_quote or {}).get("liquidity_status") == "illiquid":
                _log.info(
                    "[OPP REJECT] kalshi_id=%s poly=%s best_edge=n/a path=n/a reason=illiquid detail=%s provider=polymarket",
                    ticker or "(none)", (poly_question or "(none)")[:50], (poly_quote or {}).get("liquidity_detail", ""),
                )
                rejected_records.append({
                    "ts_iso": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                    "question": (poly_question or "")[:200] or None,
                    "reason": "illiquid",
                    "detail": (poly_quote or {}).get("liquidity_detail", ""),
                    "provider": (poly_quote or {}).get("source", "polymarket"),
                    "best_edge": None,
                    "best_path": None,
                    "threshold": _float_or_none(edge_threshold),
                    "fee_per_side": _float_or_none(opp_fee_assumption),
                    "fee_adjusted_edge": None,
                    "poly_bid": _float_or_none((poly_quote or {}).get("yes_bid")),
                    "poly_ask": _float_or_none((poly_quote or {}).get("yes_ask")),
                    "kalshi_yes_bid": None,
                    "kalshi_yes_ask": None,
                    "kalshi_synthetic": False,
                })
                continue
            if (kalshi_quote or {}).get("liquidity_status") == "illiquid":
                _log.info(
                    "[OPP REJECT] kalshi_id=%s poly=%s best_edge=n/a path=n/a reason=illiquid detail=%s provider=kalshi",
                    ticker or "(none)", (poly_question or "(none)")[:50], (kalshi_quote or {}).get("liquidity_detail", ""),
                )
                rejected_records.append({
                    "ts_iso": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                    "question": (poly_question or "")[:200] or None,
                    "reason": "illiquid",
                    "detail": (kalshi_quote or {}).get("liquidity_detail", ""),
                    "provider": (kalshi_quote or {}).get("source", "kalshi"),
                    "best_edge": None,
                    "best_path": None,
                    "threshold": _float_or_none(edge_threshold),
                    "fee_per_side": _float_or_none(opp_fee_assumption),
                    "fee_adjusted_edge": None,
                    "poly_bid": _float_or_none((poly_quote or {}).get("yes_bid")),
                    "poly_ask": _float_or_none((poly_quote or {}).get("yes_ask")),
                    "kalshi_yes_bid": _float_or_none((kalshi_quote or {}).get("yes_bid")),
                    "kalshi_yes_ask": _float_or_none((kalshi_quote or {}).get("yes_ask")),
                    "kalshi_synthetic": bool((kalshi_quote or {}).get("synthetic", False)),
                })
                continue
            bid = (poly_quote or {}).get("yes_bid")
            ask = (poly_quote or {}).get("yes_ask")
            if poly_book:
                _b, _a, bid_sz, ask_sz = polymarket_best_bid_ask(poly_book)
            else:
                bid_sz, ask_sz = None, None
            kalshi_q = kalshi_quote or {}
            kalshi_quote_status = map_provider_status(Provider.KALSHI, kalshi_fetch_status.get("status"))
            poly_quote_status = map_provider_status(Provider.POLY, poly_fetch_status)
            if bid is not None and ask is not None:
                poly_mid = (bid + ask) / 2.0
            elif bid is not None:
                poly_mid = bid
            elif ask is not None:
                poly_mid = ask
            else:
                poly_mid = None
            poly_liq = min(bid_sz or 0, ask_sz or 0) if (bid_sz is not None or ask_sz is not None) else None
        else:
            try:
                poly_book = poly_orderbook(token_id) if token_id else None
            except Exception:
                poly_book = None
                poly_fetch_status = "poly_fetch_failed"
            if ticker:
                if debug and kalshi_try_debug_count < opp_fetch_failed_debug_max:
                    try_url = "%s/markets/%s/orderbook" % (BASE_URL, ticker) if BASE_URL else "n/a"
                    _log.debug("[KALSHI BOOK TRY] ticker=%s url=%s", ticker, try_url)
                    kalshi_try_debug_count += 1
                kalshi_ob = fetch_kalshi_orderbook(ticker, kalshi_fetch_status, verbose=False)
            else:
                kalshi_ob = None
                kalshi_fetch_status["status"] = "kalshi_empty_ticker"
                kalshi_fetch_status["url"] = "n/a"
                kalshi_fetch_status["status_code"] = None
            poly_quote = get_polymarket_best_quotes(poly_book, market_id=token_id) if poly_book else None
            if poly_quote:
                _log.info(
                    "[POLY BOOK PARSED] market_id=%s yes_bid=%s yes_ask=%s no_bid=%s no_ask=%s liquidity_status=%s liquidity_detail=%s",
                    token_id,
                    poly_quote.get("yes_bid"),
                    poly_quote.get("yes_ask"),
                    poly_quote.get("no_bid"),
                    poly_quote.get("no_ask"),
                    poly_quote.get("liquidity_status", "liquid"),
                    poly_quote.get("liquidity_detail", ""),
                )
            kalshi_quote = get_kalshi_best_quotes(kalshi_ob) if kalshi_ob else None
            kalshi_quote_status = map_provider_status(Provider.KALSHI, kalshi_fetch_status.get("status"))
            poly_quote_status = map_provider_status(Provider.POLY, poly_fetch_status)

            if not poly_quote or not kalshi_quote:
                _pb, _pa = (polymarket_best_bid_ask(poly_book)[:2] if poly_book else (None, None))
                _sp = (_pa - _pb) if (_pb is not None and _pa is not None) else None
                _skip_debug_print(
                    question=poly_question, reason="fetch_failed",
                    poly_bid=_pb, poly_ask=_pa,
                    kalshi_yes_bid=(kalshi_quote or {}).get("yes_bid") if kalshi_quote else (kalshi_ob.get("yes_bid") if kalshi_ob else None),
                    kalshi_yes_ask=(kalshi_quote or {}).get("yes_ask") if kalshi_quote else (kalshi_ob.get("yes_ask") if kalshi_ob else None),
                    poly_spread=_sp, mid_filter=False,
                    synthetic=(kalshi_quote or kalshi_ob or {}).get("synthetic") if (kalshi_quote or kalshi_ob) else None,
                )
                if debug:
                    _log.debug("[OPP DEBUG] kalshi_fetch_status=%s poly_fetch_status=%s kalshi_ob=%s poly_book=%s",
                        kalshi_fetch_status, poly_fetch_status, "ok" if kalshi_ob else "None", "ok" if poly_book else "None")
                    if kalshi_quote is None and kalshi_ob is None:
                        kalshi_status = kalshi_fetch_status.get("status") or "kalshi_fetch_failed"
                        if kalshi_quote_status == QuoteStatus.PARSE_ERROR:
                            kalshi_status = "kalshi_parse_failed"
                        detail = "missing_book;kalshi:%s;%s" % (kalshi_status, ticker or "(none)")
                    elif poly_quote is None:
                        detail = "missing_book;%s;%s" % (poly_fetch_status or "poly_no_token", ticker or "(none)")
                    else:
                        detail = "missing_book;%s" % (ticker or "(none)")
                    _log.debug("[OPP REJECT] kalshi_id=%s poly=%s best_edge=n/a path=n/a reason=fetch_failed detail=%s",
                        ticker or "(none)", (poly_question or "(none)")[:50], detail)
                continue
            if (poly_quote or {}).get("liquidity_status") == "illiquid":
                _log.info(
                    "[OPP REJECT] kalshi_id=%s poly=%s best_edge=n/a path=n/a reason=illiquid detail=%s provider=polymarket",
                    ticker or "(none)", (poly_question or "(none)")[:50], (poly_quote or {}).get("liquidity_detail", ""),
                )
                rejected_records.append({
                    "ts_iso": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                    "question": (poly_question or "")[:200] or None,
                    "reason": "illiquid",
                    "detail": (poly_quote or {}).get("liquidity_detail", ""),
                    "provider": (poly_quote or {}).get("source", "polymarket"),
                    "best_edge": None,
                    "best_path": None,
                    "threshold": _float_or_none(edge_threshold),
                    "fee_per_side": _float_or_none(opp_fee_assumption),
                    "fee_adjusted_edge": None,
                    "poly_bid": _float_or_none((poly_quote or {}).get("yes_bid")),
                    "poly_ask": _float_or_none((poly_quote or {}).get("yes_ask")),
                    "kalshi_yes_bid": None,
                    "kalshi_yes_ask": None,
                    "kalshi_synthetic": False,
                })
                continue
            if (kalshi_quote or {}).get("liquidity_status") == "illiquid":
                _log.info(
                    "[OPP REJECT] kalshi_id=%s poly=%s best_edge=n/a path=n/a reason=illiquid detail=%s provider=kalshi",
                    ticker or "(none)", (poly_question or "(none)")[:50], (kalshi_quote or {}).get("liquidity_detail", ""),
                )
                rejected_records.append({
                    "ts_iso": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                    "question": (poly_question or "")[:200] or None,
                    "reason": "illiquid",
                    "detail": (kalshi_quote or {}).get("liquidity_detail", ""),
                    "provider": (kalshi_quote or {}).get("source", "kalshi"),
                    "best_edge": None,
                    "best_path": None,
                    "threshold": _float_or_none(edge_threshold),
                    "fee_per_side": _float_or_none(opp_fee_assumption),
                    "fee_adjusted_edge": None,
                    "poly_bid": _float_or_none((poly_quote or {}).get("yes_bid")),
                    "poly_ask": _float_or_none((poly_quote or {}).get("yes_ask")),
                    "kalshi_yes_bid": _float_or_none((kalshi_quote or {}).get("yes_bid")),
                    "kalshi_yes_ask": _float_or_none((kalshi_quote or {}).get("yes_ask")),
                    "kalshi_synthetic": bool((kalshi_quote or {}).get("synthetic", False)),
                })
                continue
            bid = (poly_quote or {}).get("yes_bid")
            ask = (poly_quote or {}).get("yes_ask")
            bid_sz, ask_sz = None, None
            if poly_book:
                _b, _a, bid_sz, ask_sz = polymarket_best_bid_ask(poly_book)
            if bid is not None and ask is not None:
                poly_mid = (bid + ask) / 2.0
            elif bid is not None:
                poly_mid = bid
            elif ask is not None:
                poly_mid = ask
            else:
                poly_mid = None
            poly_liq = min(bid_sz or 0, ask_sz or 0) if (bid_sz is not None or ask_sz is not None) else None
            kalshi_q = kalshi_quote or {}
        synthetic = (kalshi_q or {}).get("synthetic", False)
        threshold = edge_threshold_synth if synthetic else edge_threshold
        decision = _debug_opp_decision(
            poly_bid=bid, poly_ask=ask, poly_mid=poly_mid, poly_liq=poly_liq,
            kalshi_q=kalshi_q, threshold=threshold, synthetic=synthetic,
            question=poly_question, kalshi_ticker=ticker,
            source_fields_used=(kalshi_q or {}).get("source_fields_used"),
            mid_min=mid_min, mid_max=mid_max,
            opp_fee_assumption=opp_fee_assumption, opp_min_liquidity=opp_min_liquidity,
            max_spread_pct=max_spread_pct,
        )
        _apply_effective_prices(
            decision, poly_book, kalshi_ob, trade_sizes, max_slippage_bps,
            threshold, opp_fee_assumption,
        )
        sim_val = m.get("match_score") or m.get("similarity_total")
        edge_slippage = _float_or_none(decision.get("edge_effective")) or _float_or_none(decision.get("best_edge")) or 0.0
        similarity_val = float(sim_val) if sim_val is not None else 0.0
        similarity_val = max(0.0, min(1.0, similarity_val))
        if opp_min_liquidity and opp_min_liquidity > 0 and poly_liq is not None:
            liq_factor = min(1.0, float(poly_liq) / opp_min_liquidity)
        else:
            liq_factor = 1.0
        poly_spread_bps = 0.0
        if bid is not None and ask is not None:
            poly_spread_bps = (ask - bid) * 10000.0
        kq = kalshi_q or {}
        kalshi_spread_bps = 0.0
        if kq.get("yes_bid") is not None and kq.get("yes_ask") is not None:
            kalshi_spread_bps = (float(kq["yes_ask"]) - float(kq["yes_bid"])) * 10000.0
        spread_bps = poly_spread_bps + kalshi_spread_bps
        missing_side = (bid is None or ask is None or kq.get("yes_bid") is None or kq.get("yes_ask") is None)
        one_sided = bool((kalshi_q or {}).get("synthetic") or missing_side)
        risk_flags = {"one_sided": one_sided, "stale": False, "missing_side": missing_side}
        score_float, score_components = score_opportunity(
            edge_slippage=edge_slippage,
            similarity=similarity_val,
            liq_factor=liq_factor,
            spread_bps=spread_bps,
            risk_flags=risk_flags,
        )
        decision["score"] = score_float
        decision["score_components"] = score_components
        confidence_tier, confidence_details = assign_confidence_tier(
            score=score_float,
            similarity=similarity_val,
            liq_factor=liq_factor,
            spread_bps=spread_bps,
            risk_flags=risk_flags,
        )
        decision["confidence_tier"] = confidence_tier
        decision["confidence_details"] = confidence_details
        poly_title = (poly_question or (pm.get("title") or "").strip()) or None
        kalshi_title = (kalshi_question or (km.get("title") or "").strip()) if km else None
        scored_candidates.append({
            "decision": decision,
            "poly_market_id": token_id,
            "poly_title": poly_title[:200] if poly_title else None,
            "kalshi_ticker": ticker,
            "kalshi_title": kalshi_title[:200] if kalshi_title else None,
            "similarity": _float_or_none(sim_val),
            "similarity_text": _float_or_none(m.get("similarity_text")),
            "similarity_embed": _float_or_none(m.get("similarity_embed")) if m.get("similarity_embed") is not None else None,
            "similarity_total": _float_or_none(m.get("similarity_total") or sim_val),
        })
        if debug:
            debug_candidates.append((decision, ticker, poly_question))
            be = decision.get("best_edge")
            path = decision.get("best_path") or "n/a"
            reason = decision.get("reject_reason") or "accepted"
            detail = decision.get("reject_detail") or ""
            if decision.get("accepted"):
                _log.debug("[OPP ACCEPT] kalshi_id=%s poly=%s best_edge=%.3f path=%s reason=accepted detail=", ticker, (poly_question or "(none)")[:50], be or 0, path)
            else:
                _log.debug("[OPP REJECT] kalshi_id=%s poly=%s best_edge=%s path=%s reason=%s detail=%s",
                    ticker, (poly_question or "(none)")[:50], "%.3f" % be if be is not None else "n/a", path, reason, detail)
        if explain:
            trace = _build_explain_trace(
                poly_market_id=token_id,
                kalshi_ticker=ticker,
                poly_title=(poly_question or (pm.get("title") or "").strip()) or None,
                kalshi_title=(kalshi_question or (km.get("title") or "").strip()) or None,
                similarity=m.get("match_score") or m.get("similarity_total"),
                decision=decision,
                topic=m.get("poly_topic") or m.get("kalshi_topic"),
            )
            _log.debug("EXPLAIN %s", json.dumps(trace))
        if decision.get("accepted"):
            if min_score is not None and (decision.get("score") or 0) < min_score:
                decision["accepted"] = False
                decision["reject_reason"] = "score_below_min"
                decision["reject_detail"] = "score=%.2f < min_score=%.2f" % (decision.get("score") or 0, min_score)
                rejected_records.append({
                    "ts_iso": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                    "question": (poly_question or "")[:200] or None,
                    "reason": "score_below_min",
                    "detail": decision["reject_detail"],
                    "best_edge": _float_or_none(decision.get("best_edge")),
                    "best_path": decision.get("best_path"),
                    "threshold": _float_or_none(threshold),
                    "fee_per_side": _float_or_none(opp_fee_assumption),
                    "score": _float_or_none(decision.get("score")),
                    "min_score": min_score,
                    "poly_bid": _float_or_none(bid),
                    "poly_ask": _float_or_none(ask),
                    "kalshi_yes_bid": _float_or_none((kalshi_q or {}).get("yes_bid")),
                    "kalshi_yes_ask": _float_or_none((kalshi_q or {}).get("yes_ask")),
                    "kalshi_synthetic": bool((kalshi_q or {}).get("synthetic", False)),
                })
                continue
            liq_str = ""
            if bid_sz is not None and ask_sz is not None:
                liq_str = "bid_sz=%.0f ask_sz=%.0f" % (bid_sz, ask_sz)
            opp_legacy = {
                "question": decision.get("question", ""),
                "poly_mid": poly_mid,
                "kalshi_yes_mid": decision.get("kalshi_yes_mid"),
                "edge": decision.get("edge"),
                "abs_edge": abs(decision.get("edge", 0)),
                "quality": decision.get("quality", "unknown"),
                "liquidity": liq_str,
                "source_fields_used": decision.get("source_fields_used", []),
                "synthetic": decision.get("synthetic", False),
            }
            record = build_opportunity_record(
                question=poly_question or "",
                poly_bid=bid, poly_ask=ask, poly_bid_sz=bid_sz, poly_ask_sz=ask_sz,
                kalshi_quote=kalshi_q, decision=decision, threshold=threshold,
                fee_per_side=opp_fee_assumption, kalshi_ticker=ticker, poly_token_id=token_id,
            )
            record["liquidity"] = liq_str or None
            # Build normalized Opportunity
            poly_price = _float_or_none(record.get("poly_effective_price"))
            if poly_price is None and record.get("poly_bid") is not None and record.get("poly_ask") is not None:
                poly_price = (float(record["poly_bid"]) + float(record["poly_ask"])) / 2.0
            poly_price = poly_price if poly_price is not None else 0.0
            kalshi_price = _float_or_none(record.get("kalshi_effective_price")) or _float_or_none(record.get("kalshi_yes_mid")) or 0.0
            edge_raw = _float_or_none(decision.get("best_edge")) or 0.0
            edge_slippage = _float_or_none(decision.get("edge_effective")) or edge_raw
            sc = decision.get("score_components") or {}
            liq_score = float(sc.get("liq_factor", 0.0)) if isinstance(sc.get("liq_factor"), (int, float)) else 0.0
            opp = Opportunity(
                id=uuid.uuid4().hex,
                poly_market_id=(record.get("poly_token_id") or "").strip(),
                kalshi_market_id=(record.get("kalshi_ticker") or "").strip(),
                poly_price=poly_price,
                kalshi_price=kalshi_price,
                edge_raw=edge_raw,
                edge_slippage=edge_slippage,
                similarity=float(sim_val) if sim_val is not None else 0.0,
                trade_size=float(decision.get("trade_size") or 0.0),
                liquidity_score=liq_score,
                score=float(decision.get("score") or 0.0),
                timestamp=time.time(),
                score_components=dict(sc),
                confidence_tier=decision.get("confidence_tier") or "low",
                confidence_details=dict(decision.get("confidence_details") or {}),
            )
            opportunities.append(opp)
            opportunities_legacy.append(opp_legacy)
            comp_summary = "edge_pts=%.0f liq_pts=%.0f sim_pts=%.0f" % (
                sc.get("edge_points", 0), sc.get("liquidity_points", 0), sc.get("similarity_points", 0))
            _log.info("Opportunity created id=%s edge_bps=%.1f score=%.1f components=%s",
                opp.id, edge_slippage * 10000.0, opp.score, comp_summary)
            accepted_records.append(record)
            if decision.get("synthetic"):
                kept_opps_synth += 1
            else:
                kept_opps_real += 1
        else:
            _sp = (ask - bid) if (bid is not None and ask is not None) else None
            _mid_fail = (decision.get("reject_reason") == "bad_mid")
            _skip_debug_print(
                question=poly_question, reason=decision.get("reject_reason"),
                poly_bid=bid, poly_ask=ask,
                kalshi_yes_bid=(kalshi_q or {}).get("yes_bid"),
                kalshi_yes_ask=(kalshi_q or {}).get("yes_ask"),
                poly_spread=_sp, mid_filter=_mid_fail,
                synthetic=decision.get("synthetic") or (kalshi_q or {}).get("synthetic"),
            )
            rej = {
                "ts_iso": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                "question": (poly_question or "")[:200] or None,
                "reason": decision.get("reject_reason"),
                "detail": decision.get("reject_detail") or None,
                "provider": decision.get("reject_provider"),
                "best_edge": _float_or_none(decision.get("best_edge")),
                "best_path": decision.get("best_path"),
                "threshold": _float_or_none(threshold),
                "fee_per_side": _float_or_none(opp_fee_assumption),
                "fee_adjusted_edge": _float_or_none((decision.get("best_edge") or 0) - 2 * opp_fee_assumption),
                "poly_bid": _float_or_none(bid),
                "poly_ask": _float_or_none(ask),
                "kalshi_yes_bid": _float_or_none((kalshi_q or {}).get("yes_bid")),
                "kalshi_yes_ask": _float_or_none((kalshi_q or {}).get("yes_ask")),
                "kalshi_synthetic": bool((kalshi_q or {}).get("synthetic", False)),
            }
            rejected_records.append(rej)
    opportunities.sort(key=lambda x: x.score, reverse=True)
    opportunities_legacy.sort(key=lambda x: x["abs_edge"], reverse=True)
    return {
        "opportunities": opportunities,
        "opportunities_legacy": opportunities_legacy,
        "accepted_records": accepted_records,
        "rejected_records": rejected_records,
        "evaluated_matches": evaluated_matches,
        "skipped_bad_match": skipped_bad_match,
        "kept_opps_real": kept_opps_real,
        "kept_opps_synth": kept_opps_synth,
        "debug_candidates": debug_candidates,
        "scored_candidates": scored_candidates,
    }
