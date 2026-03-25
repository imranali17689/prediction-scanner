"""
JSONL opportunity sink: append accepted/rejected records to data/opps_accepted.jsonl and opps_rejected.jsonl.
On write failure we log and re-raise (no silent swallowing). Logs include run_id when set.
"""
import json
import logging
import os
from typing import Any

from app.logging import get_logger, get_run_id

logger = get_logger(__name__)


class JsonlOpportunitySink:
    """Appends opportunity records to JSONL files. Fails fast on OSError."""

    def __init__(
        self,
        data_dir: str,
        accepted_filename: str = "opps_accepted.jsonl",
        rejected_filename: str = "opps_rejected.jsonl",
    ):
        self._data_dir = data_dir
        self._accepted_path = os.path.join(data_dir, accepted_filename)
        self._rejected_path = os.path.join(data_dir, rejected_filename)

    def _ensure_data_dir(self) -> None:
        if not os.path.isdir(self._data_dir):
            os.makedirs(self._data_dir, exist_ok=True)

    def append_accepted(self, record: dict[str, Any]) -> None:
        """Append one accepted opportunity record to opps_accepted.jsonl. Raises OSError on failure."""
        self._ensure_data_dir()
        try:
            with open(self._accepted_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as e:
            run_id = get_run_id()
            logger.error("run_id=%s Failed to append to %s: %s", run_id, self._accepted_path, e)
            raise

    def append_rejected(self, record: dict[str, Any]) -> None:
        """Append one rejected record to opps_rejected.jsonl. Raises OSError on failure."""
        self._ensure_data_dir()
        try:
            with open(self._rejected_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as e:
            run_id = get_run_id()
            logger.error("run_id=%s Failed to append to %s: %s", run_id, self._rejected_path, e)
            raise

    @property
    def accepted_path(self) -> str:
        return self._accepted_path

    @property
    def rejected_path(self) -> str:
        return self._rejected_path
