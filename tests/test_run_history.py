"""
Tests for run history sink. Use tmp_path; no network.
"""
import json
import os

import pytest

from sinks.run_history import write_run_history

# Fields present on every run-history record (confidence_tier only for accepted)
_REQUIRED_FIELDS = [
    "timestamp",
    "poly_market_id",
    "poly_title",
    "kalshi_ticker",
    "kalshi_title",
    "match_score",
    "similarity_text",
    "similarity_embed",
    "similarity_total",
    "decision_score",
    "best_edge",
    "best_path",
    "accepted",
    "reason",
    "detail",
]


def _sample_record() -> dict:
    return {
        "timestamp": "2026-03-04T14:45:00.000Z",
        "poly_market_id": "poly-1",
        "poly_title": "Will X happen?",
        "kalshi_ticker": "TICKER-1",
        "kalshi_title": "Will X happen?",
        "match_score": 0.9,
        "similarity_text": 0.88,
        "similarity_embed": 0.92,
        "similarity_total": 0.9,
        "decision_score": 1.5,
        "best_edge": 0.02,
        "best_path": "real_two_sided",
        "accepted": True,
        "reason": None,
        "detail": None,
        "confidence_tier": "medium",
    }


def test_write_run_history_creates_file(tmp_path: pytest.TempPathFactory) -> None:
    """write_run_history creates a JSONL file in the given directory."""
    records = [_sample_record()]
    path = write_run_history(records, base_dir=str(tmp_path))
    assert path is not None
    assert os.path.isfile(path)
    assert path.endswith(".jsonl")
    assert "run_" in os.path.basename(path)


def test_write_run_history_correct_number_of_lines(tmp_path: pytest.TempPathFactory) -> None:
    """File contains exactly one JSON line per record."""
    records = [_sample_record(), _sample_record(), _sample_record()]
    path = write_run_history(records, base_dir=str(tmp_path))
    assert path is not None
    with open(path, "r", encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip()]
    assert len(lines) == 3
    for ln in lines:
        json.loads(ln)


def test_write_run_history_fields_exist(tmp_path: pytest.TempPathFactory) -> None:
    """Each record in the file contains the required fields."""
    records = [_sample_record()]
    path = write_run_history(records, base_dir=str(tmp_path))
    assert path is not None
    with open(path, "r", encoding="utf-8") as f:
        line = f.readline()
    rec = json.loads(line)
    for field in _REQUIRED_FIELDS:
        assert field in rec, "missing field %s" % field


def test_write_run_history_directory_auto_created(tmp_path: pytest.TempPathFactory) -> None:
    """Directory is created if missing."""
    sub = tmp_path / "nested" / "run_history"
    assert not sub.exists()
    records = [_sample_record()]
    path = write_run_history(records, base_dir=str(sub))
    assert path is not None
    assert sub.is_dir()
    assert os.path.isfile(path)


def test_write_run_history_empty_records_returns_none(tmp_path: pytest.TempPathFactory) -> None:
    """Empty records list returns None and does not write a file."""
    path = write_run_history([], base_dir=str(tmp_path))
    assert path is None
    assert list(tmp_path.iterdir()) == []
