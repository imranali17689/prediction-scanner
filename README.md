# Prediction Scanner

**In 30 seconds:** A Python pipeline that pulls prediction markets from **Polymarket** (Gamma + CLOB) and **Kalshi**, **matches** equivalent questions, **normalizes** quotes and order books, **filters** illiquid or wide-spread books, **scores** each evaluated pair, assigns **confidence tiers** to accepted opportunities, and writes **JSON / JSONL** artifacts—plus optional **Discord** alerts. Runs **live** over the network or **offline** via committed **replay snapshots** for tests and demos.

---

## Why this matters

The same underlying event is often traded on **multiple venues** with **different APIs, tick sizes, and liquidity**. That fragmentation makes it hard to see whether prices are **consistent** or whether a **fee- and slippage-adjusted** gap exists. This project is a **data and systems** answer: ingest both sides, align markets with text (and optional embeddings), evaluate **real order book state**, and emit **auditable outputs**—useful for research and engineering portfolios, not trading advice.

**Design note:** Connectors and sinks are separated from orchestration (`main.py`, `pipeline/`), so the same **evaluate** and **match** logic can run against **live HTTP clients** or **replay** implementations—similar to how production systems swap data sources behind stable interfaces.

---

## Tech stack

| Area | Choices |
|------|---------|
| Language | Python 3.10+ |
| HTTP | `requests` (Kalshi trade API, Polymarket CLOB, Gamma) |
| Config | `python-dotenv`, dataclasses (`app/config.py`, `config/settings.py`), CLI flags |
| Optional ML | `sentence-transformers` for semantic match similarity (`--use-embeddings`) |
| Tests | `pytest`, golden JSON under `data/golden/` |

---

## Architecture

End-to-end flow (names match the repo layout):

1. **Fetch markets** — `pipeline/fetch.py` loads Polymarket markets via `connectors/gamma.py` and Kalshi markets via `connectors/kalshi.py` (or replay clients read from a snapshot).
2. **Normalize & match** — `pipeline/match.py` builds cross-venue **candidates** (`build_candidates`), optional **embeddings** in `utils/embeddings.py`, and **blocking** in `pipeline/blocking.py` (year / entity / question-type rules).
3. **Fetch order books / quotes** — `pipeline/evaluate.py` uses `PolymarketClient` / `KalshiClient` (live) or snapshot quotes (replay); legacy paths call `connectors/polymarket.py` and `connectors/kalshi.py` helpers.
4. **Filter invalid / illiquid** — `_debug_opp_decision` rejects **missing sides**, **spread too wide**, **low depth** (`opp_min_liquidity`), **bad mid** bounds, **edge below threshold**, **fee-adjusted negative** edge; optional **slippage** via `engine/slippage.py` and `_apply_effective_prices`.
5. **Score & rank** — `engine/scoring.py` produces a **0–100** score and **score_components**; `engine/confidence.py` assigns **confidence_tier** (`high` / `medium` / `low`) and **confidence_details** on each **decision** (accepted and rejected internally).
6. **Emit outputs / alerts** — `sinks/jsonl_sink.py` (accepted/rejected JSONL), `sinks/run_history.py` (per-run JSONL), optional **`--run-report`** (`app/run_report.py`), **`--metrics-out`** (`engine/metrics.py`), **`--top-out`** (`main.py`), optional **`sinks/discord.py`**.

```
┌─────────────┐     ┌──────────────┐     ┌─────────────────┐
│   Fetch     │────▶│ Match/block  │────▶│ Evaluate books  │
│ Gamma/Kalshi│     │ pipeline/    │     │ edge, fees,     │
│ pipeline/   │     │ match.py     │     │ slippage, score │
│ fetch.py    │     │ blocking.py  │     │ evaluate.py     │
└─────────────┘     └──────────────┘     └────────┬────────┘
                                                   │
                     ┌─────────────────────────────┼─────────────────────────────┐
                     ▼                             ▼                             ▼
              JSONL sinks                   run_report /                   Discord (opt)
              persist.py                    metrics, top-out               sinks/discord.py
```

---

## Key engineering challenges

- **Inconsistent APIs** — Different field names, token IDs vs tickers, and quote shapes between Polymarket and Kalshi; handled with **normalization** (`utils/normalize.py`) and **provider clients**.
- **Missing or partial data** — Fetch failures, parse issues, or snapshots without full depth; mapped to **quote status** and **reject reasons** without crashing the run.
- **One-sided / synthetic books** — Kalshi may expose **synthetic** or incomplete YES sides; scoring uses **risk_flags** (`one_sided`, `missing_side`, `stale`) and **confidence** rules reflect that.
- **Liquidity & spread** — **Min depth**, **max spread** (decimal / bps), and optional **trade_sizes** + **max_slippage_bps** for **liquidity-adjusted** edge when level data exists.
- **False positives** — **Plausibility** (`is_plausible_match`), **blocking**, and **min_similarity** reduce bad pairs before expensive book evaluation.
- **Reliability** — Rate limiting, TTL **caches** (`utils/cache.py`), retries/backoff in Kalshi client; replay mode for **deterministic** tests.

---

## Setup

```bash
cd prediction-scanner
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
```

Optional local secrets (never commit):

```bash
cp .env.example .env
```

Optional embeddings:

```bash
pip install -r requirements.txt   # includes sentence-transformers
```

---

## Run the app

**Offline replay** (no network):

```bash
python main.py --replay data/golden/geopolitics_small.json
```

**Live run** (network):

```bash
python main.py
```

**Makefile shortcuts:** `make test`, `make replay`, `make explain`, `make outputs`.

---

## Example CLI commands

```bash
python main.py --replay data/golden/geopolitics_small.json --min-similarity 0.7 --debug
python main.py --replay data/golden/geopolitics_small.json --debug --explain
python main.py --replay data/golden/geopolitics_small.json --top-out data/out/top.json --run-report data/out/run_report.json
python main.py --replay data/golden/geopolitics_small.json --use-embeddings
```

---

## Example output

Shapes below match **`main.py`**, **`app/run_report.py`**, and **`engine/metrics.py`**. Values are from a real **`--replay data/golden/geopolitics_small.json`** run (floats rounded where helpful).

### `--top-out` (top 10 by `decision["score"]`)

Rejected rows include **`reason`** / **`detail`** (from `reject_reason` / `reject_detail`); they **omit** `confidence_tier` so they are not read as tradable recommendations.

```json
{
  "top": [
    {
      "score": 30.0,
      "similarity": 1.0,
      "best_edge": -0.02,
      "best_path": "SELL_POLY_YES_BUY_KALSHI_YES",
      "poly_market_id": "poly-taiwan-1",
      "poly_title": "Will Taiwan be invaded before 2027?",
      "kalshi_ticker": "KALSHI-TWN-1",
      "kalshi_title": "Will Taiwan be invaded before 2027?",
      "accepted": false,
      "reason": "fee_adjusted_negative",
      "detail": "best_edge=-0.020 fee_per_side=0.010 net=-0.040"
    }
  ]
}
```

When **`accepted`** is true, the same object **adds** `"confidence_tier": "high" | "medium" | "low"` (see `engine/confidence.py`).

### `--metrics-out`

```json
{
  "total_candidates": 2,
  "evaluated_matches": 2,
  "accepted_count": 0,
  "rejected_count": 2,
  "rejection_reason_histogram": {
    "fee_adjusted_negative": 2
  },
  "quote_status_histogram_by_provider": {},
  "top_accepted_edges": [],
  "run_stats": {
    "total_poly_markets_collected": 2,
    "total_kalshi_markets_collected": 2,
    "evaluated_matches": 2,
    "kept_opps_real": 0,
    "kept_opps_synth": 0,
    "skipped_bad_match": 0,
    "skipped_topic_mismatch": 0,
    "blocked_count": 0,
    "time_to_fetch_poly_sec": 0.0,
    "time_to_fetch_kalshi_sec": 0.0
  },
  "timing_sec": 0.0013
}
```

With accepts, **`top_accepted_edges`** entries use **`question`**, **`edge`**, **`abs_edge`**, **`quality`**, **`liquidity`**, **`synthetic`** (legacy dict) or simplified fields when built from **`Opportunity`** objects (`engine/metrics.py`).

### `--run-report`

Always includes **`top_opportunities`** (up to 10), serialized via **`Opportunity.to_report_dict()`** in `domain/models.py`: e.g. `id`, `poly_market_id`, `kalshi_market_id`, `poly_price`, `kalshi_price`, `edge_raw`, `edge_slippage`, `similarity`, `trade_size`, `liquidity_score`, `score`, `timestamp`, `confidence_tier`, and optionally **`score_components`** / **`confidence_details`**.

```json
{
  "run_id": "golden-geopolitics-small",
  "mode": "replay",
  "replay_source": "data/golden/geopolitics_small.json",
  "log_level": "INFO",
  "json_logs": false,
  "started_at": "2026-03-04T01:38:48.686Z",
  "finished_at": "2026-03-04T01:38:48.689Z",
  "elapsed_seconds": 0.002482,
  "counts": {
    "polymarket_markets": 2,
    "kalshi_markets": 2,
    "candidates": 2,
    "evaluated": 2,
    "accepted": 0,
    "rejected": 2
  },
  "reason_counts": {
    "accepted": {},
    "rejected": {
      "fee_adjusted_negative": 2
    }
  },
  "top_opportunities": []
}
```

**Accepted opportunity records** (JSONL sink / `build_opportunity_record` in `pipeline/evaluate.py`) additionally carry fields such as **`ts_iso`**, **`best_path`**, **`fee_adjusted_edge`**, **`poly_bid`**, **`poly_ask`**, **`kalshi_yes_bid`**, **`kalshi_yes_ask`**, **`depth_ok`**, **`confidence_tier`**, **`confidence_details`**, etc.

**Run history** (`data/run_history/`, gitignored): one JSON object per evaluated candidate; **`confidence_tier`** is included **only when `accepted`** is true (`main.py`).

---

## Configuration

- **App limits & thresholds:** `app/config.py` (`AppConfig`) and env vars documented in **`.env.example`**.
- **Matcher / scorer settings:** `config/settings.py` (`Settings`) and CLI (e.g. `--min-similarity`, `--min-edge-bps`, `--trade-sizes`, `--max-slippage-bps`, `--min-score`).
- **Discord:** `DISCORD_WEBHOOK_URL` or `--discord-webhook`; alerts gated by **`--alert-score-threshold`**.

---

## Security

- Do **not** commit **`.env`** (see `.gitignore`). Use **`.env.example`** only as a template.
- Rotate any webhook or secret that was ever exposed.

---

## Tests

```bash
pytest -q
```

---

## Future improvements

- Durable storage for run history and snapshots.
- Richer observability (metrics export, tracing).
- Additional venues where APIs permit.
- Named config profiles without code changes.

---

## License

MIT — see [LICENSE](LICENSE).

---

## Resume bullets (copy/paste)

- Built a **Python data pipeline** ingesting **Polymarket** and **Kalshi** markets, **matching** cross-venue questions with optional **embedding** similarity, and evaluating **fee- and slippage-aware** edges from **order book** data.
- Implemented **provider-style connectors**, **replay mode** for deterministic tests, **JSON metrics and run reports**, and **rule-based confidence tiers** on top of a normalized **0–100** opportunity score.
- Hardened against **partial quotes**, **one-sided books**, **rate limits**, and **wide spreads** with explicit **reject reasons**, caches, and offline **golden** regression tests.
