# Prediction Scanner

**Resume-friendly summary:** End-to-end Python pipeline that ingests prediction-market listings from **Polymarket** (Gamma + CLOB) and **Kalshi**, normalizes quotes, matches cross-venue questions with lexical (and optional embedding) similarity, filters on liquidity and spread, scores candidates, assigns rule-based **confidence tiers** for accepted opportunities, and detects **statistical edges** between venues—designed as a systems / data-engineering portfolio piece with offline replay and structured outputs.

---

Prediction Scanner is a **cross-market prediction data** tool: it fetches public market metadata and order books, aligns Polymarket and Kalshi questions, applies blocking rules and plausibility checks, then evaluates whether a **fee- and slippage-aware** edge exists between venues. It supports **live runs** (network) and **deterministic replay** from JSON snapshots for tests and demos.

### Why it matters

Prediction markets fragment liquidity and price discovery across platforms. This project shows how to **unify heterogeneous APIs**, **normalize bids/asks and depth**, **score match quality**, and **surface opportunities** with transparent metrics—without claiming execution or trading advice. It is suitable for portfolios emphasizing **data pipelines**, **API integration**, and **defensive engineering** (retries, caches, graceful degradation).

### Tech stack

| Area | Choices |
|------|---------|
| Language | Python 3.10+ |
| HTTP | `requests` (Kalshi, Polymarket CLOB, Gamma) |
| Config | `python-dotenv`, dataclass settings, CLI flags |
| Optional ML | `sentence-transformers` for semantic match similarity |
| Tests | `pytest`, golden snapshots under `data/golden/` |

### Architecture (how it works)

1. **Ingestion** — Polymarket markets via Gamma; Kalshi markets and order books via the public trade API. Token IDs and tickers drive downstream fetches.
2. **Matching** — Candidate pairs from topic overlap and text similarity (`difflib`); optional **embeddings** blend text + cosine similarity. **Blocking** drops year / entity / question-type mismatches.
3. **Quote normalization** — Best bid/ask, spread, synthetic Kalshi sides where applicable, liquidity and depth when the book provides levels.
4. **Evaluation** — For each candidate: plausibility gate, edge paths (e.g. buy Poly / sell Kalshi YES), fee-adjusted thresholds, optional **liquidity-adjusted** edge using configured trade sizes and max slippage (bps).
5. **Scoring & confidence** — Normalized 0–100 score from edge, similarity, liquidity, spread, and risk flags; **confidence tier** (`high` / `medium` / `low`) from rule thresholds (surfaced on accepted paths in user-facing JSON).
6. **Outputs** — JSONL sinks, optional run report / metrics JSON, top-by-score JSON, run-history JSONL, optional Discord alerts.

```text
Gamma / Kalshi APIs → fetch → match (+ optional embeddings + blocking)
    → evaluate (order books, edge, slippage) → score + confidence → persist / report / alert
```

### Setup

```bash
cd prediction-scanner
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
```

Copy environment template (optional):

```bash
cp .env.example .env
# Edit .env only locally; never commit .env
```

For semantic matching only:

```bash
pip install -r requirements.txt   # includes sentence-transformers
```

### Run the app

**Offline replay** (no network; uses committed golden snapshot):

```bash
python main.py --replay data/golden/geopolitics_small.json
```

**Live run** (requires network; respects API rate limits and caches):

```bash
python main.py
```

**Developer shortcuts** (see `Makefile`):

```bash
make test
make replay
make explain    # replay + debug + EXPLAIN traces
make outputs    # replay + run report + metrics under data/out/
```

### Example CLI commands

```bash
# Stricter similarity, debug logs
python main.py --replay data/golden/geopolitics_small.json --min-similarity 0.7 --debug

# Structured per-candidate traces (with --debug)
python main.py --replay data/golden/geopolitics_small.json --debug --explain

# Write top 10 scored candidates and a run report
python main.py --replay data/golden/geopolitics_small.json --top-out data/out/top.json --run-report data/out/run_report.json

# Optional embeddings (after installing sentence-transformers)
python main.py --replay data/golden/geopolitics_small.json --use-embeddings
```

### Example output

**Run report** (`--run-report`): JSON with `run_id`, mode, timestamps, counts (markets, candidates, evaluated, accepted/rejected), and `reason_counts`.

**Top opportunities** (`--top-out`): `{"top": [ ... ]}` — up to 10 entries sorted by opportunity score; each includes score, similarity, best edge/path, titles/ids, accept/reject, and **`confidence_tier` only when `accepted` is true** (rejected rows omit tier so they are not read as tradable recommendations).

**Metrics** (`--metrics-out`): Pipeline counters and timing suitable for regression baselines (`tests/test_replay_golden.py`).

**Run history**: Timestamped JSONL under `data/run_history/` (gitignored) with one line per evaluated candidate; **`confidence_tier` appears only for accepted** rows in that sink.

### Configuration

- **Thresholds and behavior**: `config/settings.py` (`Settings`) and `app/config.py` (`AppConfig`), overridable via CLI and optional env vars (see `.env.example`).
- **Discord alerts**: Optional `DISCORD_WEBHOOK_URL` in `.env` or `--discord-webhook`; only accepted opportunities at or above `--alert-score-threshold` trigger a message.

### Security

- **Do not commit `.env`.** It is listed in `.gitignore`. Use `.env.example` as the template.
- If a webhook or secret was ever committed or shared, **rotate it** in the provider’s UI before going public.

### Tests

```bash
pytest -q
```

Golden replay tests are offline and deterministic.

### Future improvements

- Pluggable storage (Postgres / object store) for run history and snapshots.
- Stronger observability (OpenTelemetry, structured metrics export).
- Additional venues or outcome mapping where APIs allow.
- Config profiles (paper vs research vs minimal) without code changes.

### License

MIT — see [LICENSE](LICENSE).
