import argparse
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv(override=True)

from app.logging import setup_logging, get_logger, new_run_id, set_run_id
from app.run_report import build_run_report, write_run_report
from app.config import AppConfig, default_config, load_config_from_env, apply_cli_overrides
from config.settings import Settings, default_settings, apply_settings_cli
from connectors.kalshi import fetch_kalshi_orderbook
from connectors.polymarket_client import PolymarketClient
from connectors.kalshi_client import KalshiClient
from domain.statuses import Provider
from sinks.jsonl_sink import JsonlOpportunitySink
from sinks.discord import send_discord_alert
from sinks.run_history import write_run_history
from utils.match import poly_text, kalshi_text, normalize_text
from pipeline.fetch import fetch_all_markets, kalshi_market_question
from pipeline.match import build_candidates, classify_topic
from pipeline.evaluate import evaluate_candidates
from pipeline.persist import persist_opportunities
from pipeline.snapshot import save_snapshot, quote_to_dict
from pipeline.recording import RecordingPolyClient, RecordingKalshiClient
from pipeline.replay import run_replay
from engine.metrics import compute_metrics, write_metrics

# One-run debug: keywords that suggest politics when found in title or rules_primary but classified as other
_POLITICS_DEBUG_KEYWORDS = ["president", "prime minister", "election", "nomination", "senate", "governor", "congress", "parliament", "chancellor"]

logger = get_logger(__name__)


def _sanity_check_persistence(cfg: AppConfig, accepted_path: str | None = None) -> None:
    """Minimal check: if accepted file exists, it is readable and has valid JSON lines."""
    path = accepted_path or cfg.accepted_path()
    if not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = [ln.strip() for ln in f if ln.strip()]
        for ln in lines[-3:]:
            json.loads(ln)
    except (OSError, json.JSONDecodeError):
        pass


def _iso_utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _write_top_out(path: str, scored_candidates: list) -> None:
    """Write top 10 decisions by score (highest first) to a JSON file. Creates parent dir if needed."""
    if not path or not scored_candidates:
        return
    dirpath = os.path.dirname(os.path.abspath(path))
    if dirpath and not os.path.isdir(dirpath):
        os.makedirs(dirpath, exist_ok=True)
        logger.info("Created output directory: %s", dirpath)
    sorted_list = sorted(scored_candidates, key=lambda x: x["decision"].get("score") or float("-inf"), reverse=True)
    top10 = sorted_list[:10]
    entries = []
    for item in top10:
        d = item["decision"]
        entry = {
            "score": d.get("score"),
            "similarity": item.get("similarity"),
            "best_edge": d.get("best_edge"),
            "best_path": d.get("best_path"),
            "poly_market_id": item.get("poly_market_id"),
            "poly_title": item.get("poly_title"),
            "kalshi_ticker": item.get("kalshi_ticker"),
            "kalshi_title": item.get("kalshi_title"),
            "accepted": d.get("accepted", False),
            "reason": d.get("reject_reason"),
            "detail": d.get("reject_detail"),
        }
        if d.get("accepted"):
            entry["confidence_tier"] = d.get("confidence_tier")
        entries.append(entry)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"top": entries}, f, indent=2, ensure_ascii=False)
    logger.info("Wrote top-out to %s", path)


def _format_alert_message(item: dict) -> str:
    """Build a compact Discord message (under ~1500 chars) for an accepted opportunity."""
    d = item.get("decision") or {}
    score = d.get("score")
    best_edge = d.get("best_edge")
    best_path = d.get("best_path")
    poly_title = (item.get("poly_title") or "").strip() or "—"
    poly_id = (item.get("poly_market_id") or "").strip() or "—"
    kalshi_title = (item.get("kalshi_title") or "").strip() or "—"
    kalshi_ticker = (item.get("kalshi_ticker") or "").strip() or "—"
    sim = item.get("similarity")
    parts = [
        "**Opportunity**",
        "score=%.2f" % (score if score is not None else 0),
        "best_edge=%s best_path=%s" % (best_edge if best_edge is not None else "n/a", best_path or "n/a"),
        "Poly: %s | %s" % (poly_title[:80] + ("..." if len(poly_title) > 80 else ""), poly_id),
        "Kalshi: %s | %s" % (kalshi_title[:80] + ("..." if len(kalshi_title) > 80 else ""), kalshi_ticker),
        "similarity=%s" % (sim if sim is not None else "n/a"),
    ]
    return "\n".join(parts)


def _build_run_history_records(scored_candidates: list) -> list[dict]:
    """Build run-history records from scored_candidates for write_run_history."""
    from datetime import timezone
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    records = []
    for item in scored_candidates or []:
        d = item.get("decision") or {}
        rec = {
            "timestamp": ts,
            "poly_market_id": item.get("poly_market_id") or "",
            "poly_title": item.get("poly_title") or "",
            "kalshi_ticker": item.get("kalshi_ticker") or "",
            "kalshi_title": item.get("kalshi_title") or "",
            "match_score": item.get("similarity_total") if item.get("similarity_total") is not None else item.get("similarity"),
            "similarity_text": item.get("similarity_text"),
            "similarity_embed": item.get("similarity_embed"),
            "similarity_total": item.get("similarity_total") if item.get("similarity_total") is not None else item.get("similarity"),
            "decision_score": d.get("score"),
            "best_edge": d.get("best_edge"),
            "best_path": d.get("best_path") or "",
            "accepted": bool(d.get("accepted")),
            "reason": d.get("reject_reason"),
            "detail": d.get("reject_detail"),
        }
        if d.get("accepted"):
            rec["confidence_tier"] = d.get("confidence_tier")
        records.append(rec)
    return records


def _write_match_debug(
    path: str,
    match_result: dict,
    polymarket_count: int,
    kalshi_count: int,
    settings: Settings,
    cfg: AppConfig,
) -> None:
    """Write near-miss match debug report to path (JSON). Only when --match-debug PATH is set."""
    top_candidate_pairs = match_result.get("debug_candidates") or []
    payload = {
        "polymarket_count": polymarket_count,
        "kalshi_count": kalshi_count,
        "settings": {
            "match_similarity_min": settings.min_similarity,
            "match_topk": getattr(settings, "match_topk", 200),
            "kalshi_match_limit": cfg.kalshi_match_limit,
            "enable_blocking": settings.enable_blocking,
            "use_embeddings": settings.use_embeddings,
        },
        "top_candidate_pairs": top_candidate_pairs,
    }
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
    except Exception as e:
        get_logger(__name__).warning("Failed to write match-debug report to %s: %s", path, e)


def _send_alerts_for_accepted(settings: Settings, scored_candidates: list) -> None:
    """Send Discord alerts for accepted opportunities with score >= alert_score_threshold."""
    webhook_url = getattr(settings, "discord_webhook_url", None)
    if not webhook_url or not str(webhook_url).strip():
        return
    threshold = getattr(settings, "alert_score_threshold", 0.0)
    for item in scored_candidates or []:
        d = item.get("decision") or {}
        if not d.get("accepted"):
            continue
        score = d.get("score")
        if score is None or score < threshold:
            continue
        msg = _format_alert_message(item)
        send_discord_alert(webhook_url, msg)


def run_once(
    cfg: AppConfig,
    jsonl_sink: JsonlOpportunitySink,
    *,
    settings: Settings | None = None,
    snapshot_out: str | None = None,
    run_id: str | None = None,
    metrics_out: str | None = None,
    run_report_path: str | None = None,
    top_out_path: str | None = None,
    log_level: str = "INFO",
    json_logs: bool = False,
    explain: bool = False,
) -> None:
    """One full pipeline run: init clients -> fetch -> match -> evaluate -> persist. Same prints as before."""
    if settings is None:
        settings = default_settings()
    run_started_at_iso = _iso_utc_now() if run_report_path else None
    poly_client = PolymarketClient()
    kalshi_client = KalshiClient(
        disable_poly_overlap_filter=cfg.disable_poly_overlap_filter,
        disable_kalshi_junk_filter=cfg.disable_kalshi_junk_filter,
    )
    record: dict = {}
    if snapshot_out and run_id:
        poly_client = RecordingPolyClient(poly_client, record)
        kalshi_client = RecordingKalshiClient(kalshi_client, record)
    clients = [poly_client, kalshi_client]
    limits_by_provider = {Provider.POLY: cfg.poly_limit, Provider.KALSHI: cfg.kalshi_match_limit}
    fetch_result = fetch_all_markets(
        clients,
        limits_by_provider,
        disable_poly_overlap_filter=cfg.disable_poly_overlap_filter,
    )
    poly_data = {
        "poly_markets": fetch_result["poly_markets"],
        "polymarket_token_ids": fetch_result["polymarket_token_ids"],
        "time_to_fetch_poly": fetch_result["time_to_fetch_poly"],
        "total_poly_markets_collected": fetch_result["total_poly_markets_collected"],
    }
    kalshi_data = {
        "raw_kalshi_list": fetch_result["raw_kalshi_list"],
        "kalshi_markets": fetch_result["kalshi_markets"],
        "time_to_fetch_kalshi": fetch_result["time_to_fetch_kalshi"],
        "total_kalshi_markets_collected": fetch_result["total_kalshi_markets_collected"],
        "filter_stats": fetch_result["filter_stats"],
    }
    total_poly = poly_data["total_poly_markets_collected"]
    token_ids = poly_data["polymarket_token_ids"]
    logger.info("Polymarket markets: %s, token_ids: %s", total_poly, len(token_ids))
    if cfg.debug:
        logger.debug("First 5 token_ids: %s", token_ids[:5])

    raw_kalshi_list = kalshi_data["raw_kalshi_list"]
    kalshi_markets_full = kalshi_data["kalshi_markets"]
    kalshi_markets = kalshi_markets_full[: cfg.kalshi_match_limit]
    logger.info("Kalshi markets used for matching (after slice): %s", len(kalshi_markets))
    for i, m in enumerate(kalshi_markets[:10], start=1):
        title = (m.get("title") or "").strip() or "(no title)"
        logger.info("Kalshi sample title (kept) %s: %s", i, title[:120] + ("..." if len(title) > 120 else ""))
    total_kalshi = kalshi_data["total_kalshi_markets_collected"]

    if cfg.debug:
        logger.debug("[KALSHI SAMPLE] first 30 markets from fetch:")
        for i, m in enumerate(raw_kalshi_list[:30]):
            ticker = (m.get("market_ticker") or m.get("ticker") or "").strip()
            title = (m.get("title") or "").strip()
            market_type = m.get("market_type") if m.get("market_type") is not None else "(not present)"
            event_ticker = m.get("event_ticker") if m.get("event_ticker") is not None else "(not present)"
            rules = (m.get("rules_primary") or "").strip()
            rules_snippet = (rules[:100] + "...") if len(rules) > 100 else rules or "(not present)"
            logger.debug("  [%d] ticker=%s title=%s market_type=%s event_ticker=%s rules_primary=%s",
                i + 1, ticker, title[:80] if title else "(none)", market_type, event_ticker, rules_snippet)

    _kalshi_title_debug_done = False
    for i, m in enumerate(raw_kalshi_list):
        ob_id = (m.get("market_ticker") or m.get("ticker") or "").strip()
        question_text = kalshi_market_question(m)
        if cfg.debug and not _kalshi_title_debug_done and "Will  become President" in (m.get("title") or ""):
            _kalshi_title_debug_done = True
            logger.debug("[KALSHI TITLE DEBUG] First market with 'Will  become President' in raw title: ticker=%s", ob_id)
            logger.debug("  chosen question (after kalshi_market_question): %s", (question_text[:120] + "...") if len(question_text) > 120 else question_text)
            candidate_keys = ["title", "subtitle", "question", "name", "description", "rules_primary", "rules_secondary", "event_title", "market_ticker", "ticker"]
            for key in candidate_keys:
                if key in m:
                    val = m[key]
                    if isinstance(val, str) and len(val) > 120:
                        val = val[:120] + "..."
                    logger.debug("  %s: %r", key, val)
            logger.debug("  market.keys(): %s", list(m.keys()))
        if i >= len(kalshi_markets):
            break

    if cfg.debug:
        logger.debug("[KALSHI POLITICS DEBUG] Examples classified as 'other' but title/rules_primary contain politics keywords (max 25):")
        _debug_count = 0
        for i, km in enumerate(kalshi_markets):
            if _debug_count >= 25:
                break
            text_used = kalshi_text(km)
            if classify_topic(text_used) != "other":
                continue
            m = raw_kalshi_list[i] if i < len(raw_kalshi_list) else {}
            title_raw = (m.get("title") or "").strip()
            rules_raw = (m.get("rules_primary") or "").strip()
            combined_check = (title_raw + " " + rules_raw).lower()
            if not any(kw in combined_check for kw in _POLITICS_DEBUG_KEYWORDS):
                continue
            _debug_count += 1
            rules_snippet = (rules_raw[:120] + "...") if len(rules_raw) > 120 else rules_raw
            logger.debug("  [%d] ticker=%s title=%s rules_primary=%s classify_topic=%s",
                _debug_count, km.get("ticker") or "", (title_raw or "")[:100], rules_snippet or "(none)", classify_topic(text_used))
        if _debug_count == 0:
            logger.debug("  (none found)")

    if not cfg.disable_poly_overlap_filter and kalshi_data.get("filter_stats"):
        fs = kalshi_data["filter_stats"]
        if cfg.debug:
            logger.debug("[KALSHI FILTER] before_filter_count=%d after_filter_count=%d fallback_used=%d",
                fs.get("before_filter_count", 0), fs.get("after_filter_count", 0), fs.get("fallback_used", 0))
    elif cfg.debug:
        logger.debug("[KALSHI FILTER] DISABLE_POLY_OVERLAP_FILTER=True, using full kalshi_markets count=%d", len(kalshi_markets))
    logger.info("Kalshi: %s markets (for matching). [KALSHI SUMMARY] markets_fetched=%d", total_kalshi, total_kalshi)
    if cfg.debug:
        seen_poly = set()
        poly_questions = []
        for pm in poly_data["poly_markets"]:
            q = poly_text(pm)
            if not q:
                continue
            key = normalize_text(q)
            if key and key not in seen_poly:
                seen_poly.add(key)
                poly_questions.append(q)
        print("\n[MATCH DEBUG] First 5 unique Polymarket questions:")
        for i, q in enumerate(poly_questions[:5], start=1):
            print(f"  [MATCH DEBUG] POLY Q{i}: {q[:80]}{'...' if len(q) > 80 else ''}")
        seen_kalshi = set()
        kalshi_strings = []
        for km in kalshi_markets:
            q = kalshi_text(km)
            if not q:
                continue
            key = normalize_text(q)
            if key and key not in seen_kalshi:
                seen_kalshi.add(key)
                kalshi_strings.append(q)
        print("[MATCH DEBUG] First 5 unique Kalshi strings:")
        for i, q in enumerate(kalshi_strings[:5], start=1):
            print(f"  [MATCH DEBUG] KALSHI Q{i}: {q[:80]}{'...' if len(q) > 80 else ''}")

    match_result = build_candidates(
        poly_data["poly_markets"],
        kalshi_markets,
        allowed_topics=cfg.allowed_topics,
        match_similarity_min=settings.min_similarity,
        use_embeddings=settings.use_embeddings,
        embed_model=settings.embed_model,
        text_weight=settings.text_weight,
        embed_weight=settings.embed_weight,
        enable_blocking=settings.enable_blocking,
        match_topk=settings.match_topk,
        match_debug_path=settings.match_debug_path,
    )
    matches = match_result["matches"]
    logger.info("[MATCH] allowed_topics=%s skipped_disallowed_topic=%d skipped_politics_subtopic_mismatch=%d blocked_count=%d",
        cfg.allowed_topics, match_result["skipped_disallowed_topic"], match_result["skipped_politics_subtopic_mismatch"], match_result.get("blocked_count", 0))
    logger.info("[MATCH] poly_per_topic=%s kalshi_per_topic=%s poly_politics_subtopic=%s kalshi_politics_subtopic=%s skipped_topic_mismatch=%d",
        match_result["poly_per_topic"], match_result["kalshi_per_topic"],
        match_result["poly_politics_subtopic_counts"], match_result["kalshi_politics_subtopic_counts"],
        match_result["skipped_topic_mismatch"])
    logger.info("[MATCH] Top 5 Polymarket–Kalshi matches (by similarity):")
    for m in matches[:5]:
        pm, km = m.get("poly_market"), m.get("kalshi_market")
        poly_raw_title = (pm.get("question") or pm.get("title") or "").strip() if pm else ""
        poly_matching_text = poly_text(pm) if pm else ""
        kalshi_raw_title = (km.get("raw_title") or "").strip() if km else ""
        kalshi_matching_text = (km.get("title") or kalshi_text(km) or "").strip() if km else ""
        poly_topic = m.get("poly_topic", "?")
        kalshi_topic = m.get("kalshi_topic", "?")
        logger.info("  POLY topic=%s raw_title: %s", poly_topic, poly_raw_title[:80] + ("..." if len(poly_raw_title) > 80 else ""))
        logger.info("  POLY matching_text: %s", (poly_matching_text[:80] + "..." if len(poly_matching_text) > 80 else poly_matching_text))
        logger.info("  KALSHI topic=%s raw_title: %s", kalshi_topic, kalshi_raw_title[:80] + ("..." if len(kalshi_raw_title) > 80 else ""))
        logger.info("  KALSHI matching_text: %s", (kalshi_matching_text[:80] + "..." if len(kalshi_matching_text) > 80 else kalshi_matching_text))
        logger.info("  SIMILARITY: %s", m.get("match_score") or m.get("similarity_total"))
    if not matches:
        logger.info("(no matches)")

    if settings.match_debug_path:
        _write_match_debug(
            settings.match_debug_path,
            match_result,
            len(poly_data["poly_markets"]),
            len(kalshi_markets),
            settings,
            cfg,
        )

    clients_by_provider = {Provider.POLY: poly_client, Provider.KALSHI: kalshi_client}
    results = evaluate_candidates(
        matches=matches,
        poly_markets=poly_data["poly_markets"],
        kalshi_markets=kalshi_markets,
        clients_by_provider=clients_by_provider,
        max_edge_candidates=cfg.max_edge_candidates,
        edge_threshold=settings.edge_threshold_decimal(),
        edge_threshold_synth=cfg.edge_threshold_synth,
        opp_fee_assumption=cfg.opp_fee_assumption,
        opp_min_liquidity=settings.min_liquidity_usd,
        opp_fetch_failed_debug_max=cfg.opp_fetch_failed_debug_max,
        match_similarity_min=settings.min_similarity,
        max_spread_pct=settings.max_spread_decimal(),
        trade_sizes=list(settings.trade_sizes),
        max_slippage_bps=settings.max_slippage_bps,
        min_score=settings.min_score,
        debug=cfg.debug,
        explain=explain,
    )
    persist_opportunities(jsonl_sink, results["accepted_records"], results["rejected_records"])
    if settings:
        _send_alerts_for_accepted(settings, results.get("scored_candidates", []))
    run_history_records = _build_run_history_records(results.get("scored_candidates", []))
    if run_history_records:
        write_run_history(run_history_records)

    if snapshot_out and run_id and record:
        quotes_by_key = {}
        for k, (q, s) in record.items():
            status_val = s if isinstance(s, dict) else {"status": s}
            quotes_by_key[k] = {"quote": quote_to_dict(q), "status": status_val}
        save_snapshot(
            snapshot_out,
            run_id,
            {"POLY": poly_data["poly_markets"], "KALSHI": kalshi_data["kalshi_markets"]},
            quotes_by_key,
        )

    _sanity_check_persistence(cfg)
    opportunities = results["opportunities"]
    opportunities_legacy = results.get("opportunities_legacy", [])
    evaluated_matches = results["evaluated_matches"]
    skipped_bad_match = results["skipped_bad_match"]
    kept_opps_real = results["kept_opps_real"]
    kept_opps_synth = results["kept_opps_synth"]
    debug_candidates = results["debug_candidates"]
    time_to_fetch_poly = poly_data["time_to_fetch_poly"]
    time_to_fetch_kalshi = kalshi_data["time_to_fetch_kalshi"]
    total_markets_considered = len(poly_data["poly_markets"]) + len(kalshi_markets)
    logger.info("[TIMING] time_to_fetch_poly=%.2fs time_to_fetch_kalshi=%.2fs total_markets_considered=%d total_poly_markets_collected=%d total_kalshi_markets_collected=%d",
        time_to_fetch_poly, time_to_fetch_kalshi, total_markets_considered, total_poly, total_kalshi)
    logger.info("[MATCH] kalshi_markets_for_matching=%d poly_markets=%d skipped_bad_match=%d skipped_topic_mismatch=%d",
        len(kalshi_markets), len(poly_data["poly_markets"]), skipped_bad_match, match_result["skipped_topic_mismatch"])
    logger.info("[OPPORTUNITY SUMMARY] evaluated_matches=%d kept_opps_real=%d kept_opps_synth=%d skipped=%d skipped_bad_match=%d",
        evaluated_matches, kept_opps_real, kept_opps_synth, evaluated_matches - kept_opps_real - kept_opps_synth, skipped_bad_match)
    logger.info("===== TOP OPPORTUNITIES =====")
    if cfg.debug and debug_candidates:
        debug_candidates.sort(key=lambda t: t[0].get("best_edge") or -999.0, reverse=True)
        logger.debug("(DEBUG) Top 5 best_edge candidates (ACCEPT/REJECT):")
        for decision, kid, pq in debug_candidates[:5]:
            be = decision.get("best_edge")
            path = decision.get("best_path") or "n/a"
            reason = decision.get("reject_reason") or "accepted"
            status = "ACCEPT" if decision.get("accepted") else "REJECT"
            logger.debug("  [%s] kalshi_id=%s poly=%s best_edge=%s path=%s reason=%s",
                status, kid, (pq or "")[:45], "%.3f" % be if be is not None else "n/a", path, reason)
    if not opportunities:
        logger.info("(no opportunities with valid data)")
    else:
        for opp in opportunities[:10]:
            logger.info("[OPP] id=%s edge_slippage=%.4f score=%.4f poly=%s kalshi=%s",
                opp.id, opp.edge_slippage, opp.score, opp.poly_market_id or "—", opp.kalshi_market_id or "—")

    if metrics_out:
        run_stats = {
            "total_poly_markets_collected": total_poly,
            "total_kalshi_markets_collected": total_kalshi,
            "evaluated_matches": evaluated_matches,
            "kept_opps_real": kept_opps_real,
            "kept_opps_synth": kept_opps_synth,
            "skipped_bad_match": skipped_bad_match,
            "skipped_topic_mismatch": match_result["skipped_topic_mismatch"],
            "time_to_fetch_poly_sec": time_to_fetch_poly,
            "time_to_fetch_kalshi_sec": time_to_fetch_kalshi,
        }
        metrics = compute_metrics(
            total_candidates=len(match_result["matches"]),
            evaluated_matches=evaluated_matches,
            accepted_records=results["accepted_records"],
            rejected_records=results["rejected_records"],
            opportunities=opportunities_legacy,
            run_stats=run_stats,
            timing_sec=None,
        )
        write_metrics(metrics_out, metrics)

    if run_report_path and run_id:
        finished_at_iso = _iso_utc_now()
        try:
            started_dt = datetime.fromisoformat(run_started_at_iso.replace("Z", "+00:00"))
            finished_dt = datetime.fromisoformat(finished_at_iso.replace("Z", "+00:00"))
            elapsed_sec = (finished_dt - started_dt).total_seconds()
        except Exception:
            elapsed_sec = 0.0
        counts = {
            "polymarket_markets": total_poly,
            "kalshi_markets": total_kalshi,
            "candidates": len(match_result["matches"]),
            "evaluated": evaluated_matches,
            "accepted": len(results["accepted_records"]),
            "rejected": len(results["rejected_records"]),
        }
        report = build_run_report(
            run_id=run_id,
            mode="live",
            replay_source=None,
            log_level=log_level,
            json_logs=json_logs,
            started_at=run_started_at_iso,
            finished_at=finished_at_iso,
            elapsed_seconds=elapsed_sec,
            counts=counts,
            accepted_records=results["accepted_records"],
            rejected_records=results["rejected_records"],
            top_opportunities=opportunities[:10],
        )
        write_run_report(run_report_path, report)

    if top_out_path:
        _write_top_out(top_out_path, results.get("scored_candidates", []))


def main():
    parser = argparse.ArgumentParser(description="Prediction scanner: Polymarket & Kalshi")
    parser.add_argument("--debug", action="store_true", help="Enable DEBUG log level and extra debug output")
    parser.add_argument("--log-level", type=str, default="INFO", metavar="LEVEL", help="Logging level (default: INFO); e.g. DEBUG, INFO, WARNING")
    parser.add_argument("--json-logs", action="store_true", help="Emit one JSON object per log line (for machine parsing)")
    parser.add_argument("--debug-kalshi-book", type=str, metavar="TICKER", default=None, help="Fetch only this Kalshi orderbook, log URL/status/top 5 bids-asks, then exit")
    parser.add_argument("--snapshot-out", type=str, metavar="PATH", default=None, help="Write snapshot (markets+quotes) to PATH after live run")
    parser.add_argument("--replay", type=str, metavar="PATH", default=None, help="Offline run: run pipeline from snapshot at PATH (no network)")
    parser.add_argument("--replay-limit", type=int, metavar="N", default=None, help="Limit candidates/markets in replay for speed")
    parser.add_argument("--metrics-out", type=str, metavar="PATH", default=None, help="Write metrics JSON to PATH after run (parent dir created if missing)")
    parser.add_argument("--run-report", type=str, metavar="PATH", default=None, help="Write a single JSON run report to PATH at end of run (parent dir created if missing)")
    parser.add_argument("--explain", action="store_true", help="Emit per-candidate decision trace logs at DEBUG level; use with --debug to see them")
    parser.add_argument("--min-similarity", type=float, default=None, metavar="FLOAT", help="Min match similarity (0–1); default 0.65")
    parser.add_argument("--min-edge-bps", type=float, default=None, metavar="BPS", help="Min edge in basis points (e.g. -10000 = -1.0); default -10000")
    parser.add_argument("--min-liquidity-usd", type=float, default=None, metavar="USD", help="Min liquidity (USD); default 50")
    parser.add_argument("--max-spread-bps", type=float, default=None, metavar="BPS", help="Max spread in basis points (e.g. 2000 = 0.20); default 2000")
    parser.add_argument("--alert-score-threshold", type=float, default=None, metavar="FLOAT", help="Alert score threshold; default 0.0")
    parser.add_argument("--top-out", type=str, default=None, metavar="PATH", help="Write top 10 decisions by score (JSON) to PATH")
    parser.add_argument("--use-embeddings", action="store_true", help="Use semantic embeddings in addition to text similarity for matching")
    parser.add_argument("--embed-model", type=str, default=None, metavar="MODEL", help="Sentence-transformers model (default: all-MiniLM-L6-v2)")
    parser.add_argument("--text-weight", type=float, default=None, metavar="FLOAT", help="Weight for text similarity when embeddings enabled (default: 0.5)")
    parser.add_argument("--embed-weight", type=float, default=None, metavar="FLOAT", help="Weight for embedding similarity when embeddings enabled (default: 0.5)")
    parser.add_argument("--disable-blocking", action="store_true", help="Disable blocking rules (year/entity/question-type mismatch)")
    parser.add_argument("--disable-kalshi-junk-filter", action="store_true", help="Bypass Kalshi junk filter for debugging (keep all markets, still log reject reasons)")
    parser.add_argument("--match-debug", type=str, default=None, metavar="PATH", help="Write match near-miss debug report (JSON) to PATH")
    parser.add_argument("--match-topk", type=int, default=None, metavar="INT", help="Two-stage matcher: top-K candidates per poly in recall stage (default: 200)")
    parser.add_argument("--kalshi-match-limit", type=int, default=None, metavar="INT", help="Max Kalshi markets used for matching (default: 300)")
    parser.add_argument("--discord-webhook", type=str, default=None, metavar="URL", help="Discord webhook URL for alerts (or set DISCORD_WEBHOOK_URL)")
    parser.add_argument("--test-discord", action="store_true", help="Send a test message to the configured Discord webhook and exit")
    parser.add_argument("--trade-sizes", type=str, default=None, metavar="LIST", help="Comma-separated trade sizes in contracts (e.g. 25,50,100); default 25,50,100")
    parser.add_argument("--max-slippage-bps", type=int, default=None, metavar="BPS", help="Max slippage in basis points (e.g. 200 = 2.00%%); default 200")
    parser.add_argument("--min-score", type=float, default=None, metavar="FLOAT", help="Min normalized score (0–100) to accept/alert; default 0")
    args = parser.parse_args()
    if args.debug:
        os.environ["DEBUG"] = "1"

    level = logging.DEBUG if args.debug else getattr(logging, (args.log_level or "INFO").upper(), logging.INFO)
    setup_logging(level=level, json_logs=args.json_logs)
    run_id = new_run_id()
    set_run_id(run_id)
    log = get_logger(__name__)
    log.info("run_id=%s", run_id)

    if args.debug_kalshi_book is not None:
        ticker = args.debug_kalshi_book.strip()
        out = {}
        book = fetch_kalshi_orderbook(ticker, out, verbose=True)
        log.info("HTTP status: %s status: %s", out.get("status_code", "n/a"), out.get("status", "n/a"))
        if book:
            log.info("yes_bid=%s yes_ask=%s no_bid=%s no_ask=%s",
                book.get("yes_bid"), book.get("yes_ask"), book.get("no_bid"), book.get("no_ask"))
            log.info("has_yes_bids=%s has_yes_asks=%s", book.get("yes_bid") is not None, book.get("yes_ask") is not None)
            raw_ob = (book.get("raw") or {}).get("orderbook") or {}
            yes_side = raw_ob.get("yes")
            no_side = raw_ob.get("no")
            if isinstance(yes_side, list):
                log.info("bids_yes (top 5): %s", yes_side[:5])
            elif isinstance(yes_side, dict):
                log.info("bids_yes (top 5): %s", (yes_side.get("bids") or yes_side.get("bid") or [])[:5])
                log.info("asks_yes (top 5): %s", (yes_side.get("asks") or yes_side.get("ask") or [])[:5])
            if isinstance(no_side, list):
                log.info("bids_no (top 5): %s", no_side[:5])
            elif isinstance(no_side, dict):
                log.info("bids_no (top 5): %s", (no_side.get("bids") or no_side.get("bid") or [])[:5])
                log.info("asks_no (top 5): %s", (no_side.get("asks") or no_side.get("ask") or [])[:5])
        else:
            log.info("response_snippet: %s", repr((out.get("response_snippet") or "")[:300]))
        return

    cfg = load_config_from_env()
    cfg = apply_cli_overrides(cfg, args)
    settings = apply_settings_cli(default_settings(), args)
    jsonl_sink = JsonlOpportunitySink(cfg.data_dir, cfg.accepted_filename, cfg.rejected_filename)

    if args.test_discord:
        webhook_url = getattr(settings, "discord_webhook_url", None)
        if not webhook_url or not str(webhook_url).strip():
            log.error("Discord webhook not configured")
            print("Discord webhook not configured. Set DISCORD_WEBHOOK_URL in .env or use --discord-webhook")
            sys.exit(1)
        tail = webhook_url.strip()[-12:] if len(webhook_url.strip()) >= 12 else "(redacted)"
        log.info("Discord webhook loaded (tail=%s)", tail)
        payload = {"content": "prediction scanner test (python) ✅"}
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            webhook_url.strip(),
            data=data,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "curl/8.0",
                "Accept": "*/*",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status in (200, 204):
                    print("Discord test message sent")
                    sys.exit(0)
                print("Discord test message FAILED (HTTP %s)" % resp.status)
                sys.exit(1)
        except urllib.error.HTTPError as e:
            body_b = b""
            try:
                body_b = e.read()
            except Exception:
                pass
            snippet = body_b.decode("utf-8", errors="replace")[:300] if body_b else ""
            print("Discord test message FAILED (HTTP %s)" % e.code)
            print("body snippet: %s" % snippet)
            sys.exit(1)
        except Exception:
            print("Discord test message FAILED")
            sys.exit(1)

    if args.replay:
        replay_started_at_iso = _iso_utc_now() if args.run_report else None
        replay_result = run_replay(
            args.replay,
            replay_limit=args.replay_limit,
            allowed_topics=cfg.allowed_topics,
            match_similarity_min=settings.min_similarity,
            max_edge_candidates=cfg.max_edge_candidates,
            edge_threshold=settings.edge_threshold_decimal(),
            edge_threshold_synth=cfg.edge_threshold_synth,
            opp_fee_assumption=cfg.opp_fee_assumption,
            opp_min_liquidity=settings.min_liquidity_usd,
            max_spread_pct=settings.max_spread_decimal(),
            trade_sizes=list(settings.trade_sizes),
            max_slippage_bps=settings.max_slippage_bps,
            min_score=settings.min_score,
            explain=args.explain,
            use_embeddings=settings.use_embeddings,
            embed_model=settings.embed_model,
            text_weight=settings.text_weight,
            embed_weight=settings.embed_weight,
            enable_blocking=settings.enable_blocking,
        )
        persist_opportunities(
            jsonl_sink,
            replay_result["accepted_records"],
            replay_result["rejected_records"],
        )
        _send_alerts_for_accepted(settings, replay_result.get("scored_candidates", []))
        run_history_records = _build_run_history_records(replay_result.get("scored_candidates", []))
        if run_history_records:
            write_run_history(run_history_records)
        if args.metrics_out:
            metrics = compute_metrics(
                total_candidates=len(replay_result["match_result"]["matches"]),
                evaluated_matches=replay_result["evaluated_matches"],
                accepted_records=replay_result["accepted_records"],
                rejected_records=replay_result["rejected_records"],
                opportunities=replay_result.get("opportunities_legacy", replay_result["opportunities"]),
                run_stats=replay_result["run_stats"],
                timing_sec=replay_result["timing_sec"],
            )
            write_metrics(args.metrics_out, metrics)
        if args.run_report:
            finished_at_iso = _iso_utc_now()
            r_id = replay_result["run_id"]
            elapsed = replay_result["timing_sec"]
            counts = {
                "polymarket_markets": replay_result["run_stats"]["total_poly_markets_collected"],
                "kalshi_markets": replay_result["run_stats"]["total_kalshi_markets_collected"],
                "candidates": len(replay_result["match_result"]["matches"]),
                "evaluated": replay_result["evaluated_matches"],
                "accepted": len(replay_result["accepted_records"]),
                "rejected": len(replay_result["rejected_records"]),
            }
            report = build_run_report(
                run_id=r_id,
                mode="replay",
                replay_source=args.replay,
                log_level=args.log_level or "INFO",
                json_logs=args.json_logs,
                started_at=replay_started_at_iso,
                finished_at=finished_at_iso,
                elapsed_seconds=elapsed,
                counts=counts,
                accepted_records=replay_result["accepted_records"],
                rejected_records=replay_result["rejected_records"],
                top_opportunities=replay_result.get("opportunities", [])[:10],
            )
            write_run_report(args.run_report, report)
        if args.top_out:
            _write_top_out(args.top_out, replay_result.get("scored_candidates", []))
        log.info("[REPLAY] run_id=%s timing_sec=%.2f evaluated=%d accepted=%d rejected=%d",
            replay_result["run_id"], replay_result["timing_sec"],
            replay_result["evaluated_matches"], len(replay_result["accepted_records"]), len(replay_result["rejected_records"]))
        return

    run_once(
        cfg,
        jsonl_sink,
        settings=settings,
        snapshot_out=args.snapshot_out,
        run_id=run_id if args.snapshot_out else None,
        metrics_out=args.metrics_out,
        run_report_path=args.run_report,
        top_out_path=args.top_out,
        log_level=args.log_level or "INFO",
        json_logs=args.json_logs,
        explain=args.explain,
    )
    try:
        while True:
            run_once(
                cfg,
                jsonl_sink,
                settings=settings,
                snapshot_out=args.snapshot_out,
                run_id=new_run_id() if args.snapshot_out else None,
                metrics_out=args.metrics_out,
                run_report_path=args.run_report,
                top_out_path=args.top_out,
                log_level=args.log_level or "INFO",
                json_logs=args.json_logs,
                explain=args.explain,
            )
            time.sleep(cfg.loop_sleep_sec)
    except KeyboardInterrupt:
        log.info("Stopped.")
        return


if __name__ == "__main__":
    main()
