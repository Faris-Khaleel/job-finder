"""Structured logging with run/task correlation."""

from __future__ import annotations

import json
import logging
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

run_id_var: ContextVar[str | None] = ContextVar("leadforge_run_id", default=None)
task_id_var: ContextVar[str | None] = ContextVar("leadforge_task_id", default=None)
stage_var: ContextVar[str | None] = ContextVar("leadforge_stage", default=None)


@contextmanager
def log_context(*, run_id: str | None = None, task_id: str | None = None, stage: str | None = None):
    tokens = (
        run_id_var.set(run_id),
        task_id_var.set(task_id),
        stage_var.set(stage),
    )
    try:
        yield
    finally:
        run_id_var.reset(tokens[0])
        task_id_var.reset(tokens[1])
        stage_var.reset(tokens[2])


class JsonFormatter(logging.Formatter):
    """One JSON object per log line, with correlation ids when present."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, var in (
            ("run_id", run_id_var),
            ("task_id", task_id_var),
            ("stage", stage_var),
        ):
            value = var.get()
            if value:
                payload[key] = value
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(level: int = logging.INFO, *, json_format: bool = True) -> None:
    root = logging.getLogger()
    root.setLevel(level)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        JsonFormatter() if json_format else logging.Formatter("%(levelname)s %(name)s: %(message)s")
    )
    root.handlers = [handler]
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(max(level, logging.WARNING))
