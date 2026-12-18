"""Centralized Structured Logging & In-Memory Observability Metrics."""
import logging
import os
import secrets
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"

_metrics_lock = threading.Lock()
_metrics = {
    "http_requests_total": 0,
    "http_errors_total": 0,
    "audit_logs_written_total": 0,
    "audit_log_failures_total": 0,
    "uploads_ingested_total": 0,
    "uploads_rejected_total": 0,
    "duplicate_uploads_blocked_total": 0,
    "gemini_calls_total": 0,
    "gemini_timeouts_or_errors_total": 0,
    "rate_limit_blocks_total": 0,
}


def _configure_root_logger() -> logging.Logger:
    logger = logging.getLogger("carbon_tracker")
    if logger.handlers:
        return logger

    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logger.setLevel(level)
    logger.propagate = False

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s:%(funcName)s:%(lineno)d | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )

    stream_handler = logging.StreamHandler(sys.stderr)
    stream_handler.setFormatter(fmt)
    logger.addHandler(stream_handler)

    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            LOG_DIR / "app.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    except OSError as exc:
        logger.warning("File logging disabled (could not open logs/app.log): %s", exc)

    return logger


logger = _configure_root_logger()


def get_logger(child_name: str = "") -> logging.Logger:
    return logger.getChild(child_name) if child_name else logger


def make_error_ref() -> str:
    """Generate a short correlation reference ID so users see clean errors while logs keep tracebacks."""
    return f"ERR-{secrets.token_hex(4)}"


def increment_metric(name: str, amount: int = 1) -> None:
    with _metrics_lock:
        _metrics[name] = _metrics.get(name, 0) + amount


def get_metrics_snapshot() -> dict[str, int]:
    with _metrics_lock:
        return dict(_metrics)
