from __future__ import annotations

import json
import logging
import sys
from typing import Any

try:  # pragma: no cover - exercised implicitly depending on env
    import structlog  # type: ignore
except Exception:  # pragma: no cover - fallback path
    structlog = None


class _FallbackLogger:
    def __init__(self, name: str) -> None:
        self._logger = logging.getLogger(name)

    def _emit(self, level: str, event: str, **kwargs: Any) -> None:
        payload = {"event": event, **kwargs}
        self._logger.log(getattr(logging, level.upper()), json.dumps(payload, default=str))

    def info(self, event: str, **kwargs: Any) -> None:
        self._emit("INFO", event, **kwargs)

    def warning(self, event: str, **kwargs: Any) -> None:
        self._emit("WARNING", event, **kwargs)

    def error(self, event: str, **kwargs: Any) -> None:
        self._emit("ERROR", event, **kwargs)


def configure_logging(level: str = "INFO") -> None:
    resolved_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=resolved_level,
    )
    if structlog is not None:
        structlog.configure(
            processors=[
                structlog.processors.TimeStamper(fmt="iso", utc=True),
                structlog.processors.add_log_level,
                structlog.processors.JSONRenderer(),
            ],
            wrapper_class=structlog.make_filtering_bound_logger(resolved_level),
        )


def get_logger(name: str):
    if structlog is not None:
        return structlog.get_logger(name)
    return _FallbackLogger(name)
