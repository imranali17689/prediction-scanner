"""
Standard logging setup: run_id in format, optional JSON logs.
Single run_id per process (set at startup) for log correlation.
"""
import json
import logging
import sys
import uuid
from contextvars import ContextVar

# Current run_id for this context (set by main at start of run)
_run_id_ctx: ContextVar[str] = ContextVar("run_id", default="")


def new_run_id() -> str:
    """Return a short uuid for this run (e.g. for log correlation)."""
    return uuid.uuid4().hex[:12]


def set_run_id(run_id: str) -> None:
    """Set the current run_id so log format can include it."""
    _run_id_ctx.set(run_id)


def get_run_id() -> str:
    """Return the current run_id (empty if not set)."""
    return _run_id_ctx.get()


class RunIdFilter(logging.Filter):
    """Add run_id to each LogRecord from context so formatter can use %(run_id)s."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "run_id"):
            record.run_id = get_run_id()
        return True


def setup_logging(
    level: str | int = "INFO",
    json_logs: bool = False,
) -> logging.Logger:
    """
    Configure root logger: timestamp, level, run_id, module, message.
    When json_logs=True, emit one JSON object per line (for log aggregators).
    Returns the root logger.
    """
    if isinstance(level, str):
        level = getattr(logging, level.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    # Ensure run_id is on every record (for formatter); add filter if not already
    if not any(isinstance(f, RunIdFilter) for f in root.filters):
        root.addFilter(RunIdFilter())
    # Avoid duplicate handlers when e.g. tests call setup_logging
    if root.handlers:
        for h in root.handlers:
            h.setLevel(level)
        return root
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)
    if json_logs:

        def json_formatter(record: logging.LogRecord) -> str:
            d = {
                "timestamp": logging.Formatter().formatTime(record, "%Y-%m-%dT%H:%M:%S"),
                "level": record.levelname,
                "run_id": getattr(record, "run_id", ""),
                "logger": record.name,
                "message": record.getMessage(),
            }
            if record.exc_info:
                d["exc_info"] = logging.Formatter().formatException(record.exc_info)
            return json.dumps(d, ensure_ascii=False) + "\n"

        handler.setFormatter(type("JsonFormatter", (), {"format": json_formatter})())
    else:
        # Use a Formatter that defaults run_id to "" if not set (e.g. before filter runs)
        class FormatterWithRunId(logging.Formatter):
            def format(self, record: logging.LogRecord) -> str:
                if not hasattr(record, "run_id"):
                    record.run_id = get_run_id()
                return super().format(record)

        formatter = FormatterWithRunId(
            "%(asctime)s [%(levelname)s] run_id=%(run_id)s %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
    root.addHandler(handler)
    return root


def get_logger(name: str) -> logging.Logger:
    """Return a logger for the given name (run_id is added by RunIdFilter)."""
    return logging.getLogger(name)
