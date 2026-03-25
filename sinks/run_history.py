"""
Run history: persist every evaluated opportunity to a timestamped JSONL file.
Does not replace opps_accepted.jsonl / opps_rejected.jsonl; this is an additional dataset.
"""
import json
import logging
import os
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

DEFAULT_RUN_HISTORY_DIR = "data/run_history"


def write_run_history(
    records: list[dict],
    *,
    base_dir: str | None = None,
) -> str | None:
    """
    Write records as JSON lines to run_YYYYMMDD_HHMM.jsonl (UTC). Creates base_dir if missing.
    Returns the file path written, or None on failure (logs warning, does not raise).
    """
    if base_dir is None:
        base_dir = DEFAULT_RUN_HISTORY_DIR
    if not records:
        return None
    try:
        os.makedirs(base_dir, exist_ok=True)
    except OSError as e:
        logger.warning("[RUN HISTORY] failed to create directory %s: %s", base_dir, e)
        return None
    now = datetime.now(timezone.utc)
    filename = "run_%04d%02d%02d_%02d%02d.jsonl" % (
        now.year, now.month, now.day, now.hour, now.minute,
    )
    path = os.path.join(base_dir, filename)
    try:
        with open(path, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        logger.info("[RUN HISTORY] wrote %d records to %s", len(records), path)
        return path
    except OSError as e:
        logger.warning("[RUN HISTORY] failed to write %s: %s", path, e)
        return None
