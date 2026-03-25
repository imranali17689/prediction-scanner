#!/usr/bin/env bash
# Run replay with --debug --explain and print only EXPLAIN lines.
# Optional: pass --json-logs to get JSON log lines, then filter EXPLAIN.
# Usage: ./scripts/explain_grep.sh [optional extra args for main.py]
set -e
cd "$(dirname "$0")/.."
python main.py --replay data/golden/geopolitics_small.json --debug --explain "$@" 2>&1 | grep -- "EXPLAIN "
