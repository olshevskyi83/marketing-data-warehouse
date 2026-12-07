import json
import logging
import os
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.config import get_settings


class JsonFormatter(logging.Formatter):
    def __init__(self, version: str, git_commit: str):
        super().__init__()
        self.version = version
        self.git_commit = git_commit

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "version": self.version,
            "git_commit": self.git_commit,
        }
        for key in ("execution_id", "request_id", "duration_ms", "event", "workspace_slug", "details"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def setup_logging() -> logging.Logger:
    settings = get_settings()
    log_dir = Path(settings.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "warehouse.jsonl"

    formatter = JsonFormatter(settings.app_version, settings.git_commit)
    logger = logging.getLogger("warehouse")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    file_handler = RotatingFileHandler(log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    return logger


def get_logger() -> logging.Logger:
    logger = logging.getLogger("warehouse")
    if not logger.handlers:
        return setup_logging()
    return logger
