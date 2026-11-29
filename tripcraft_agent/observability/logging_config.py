"""Structured JSON logging with automatic PII scrubbing and OpenTelemetry correlation.

Replaces all ad-hoc `print()` calls with structured JSON logs (`structlog` with a
stdlib JSON fallback) compatible with Google Cloud Logging. Every emitted log record
is automatically passed through `PIIRedactor` and annotated with active OpenTelemetry
`trace_id` and `span_id` fields.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from tripcraft_agent.config import settings
from tripcraft_agent.observability.pii_redactor import get_pii_redactor
from tripcraft_agent.observability.tracing import get_current_trace_context

try:
    import structlog

    _STRUCTLOG_AVAILABLE = True
except ImportError:
    structlog = None  # type: ignore[assignment]
    _STRUCTLOG_AVAILABLE = False

_LOGGING_CONFIGURED = False


def _inject_trace_context(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Structlog processor attaching OpenTelemetry `trace_id` and `span_id`."""
    trace_id, span_id = get_current_trace_context()
    if trace_id:
        event_dict["trace_id"] = trace_id
        event_dict["span_id"] = span_id
    return event_dict


def _redact_pii_processor(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Structlog processor scrubbing PII from all event keys before serialization."""
    redactor = get_pii_redactor()
    return redactor.redact_payload(event_dict)


class _StdlibJsonLoggerAdapter:
    """Structured JSON logger wrapper used when `structlog` is not installed."""

    def __init__(self, name: str) -> None:
        self._logger = logging.getLogger(name)
        self._name = name

    def _emit(self, level: int, event: str, **kwargs: Any) -> None:
        redactor = get_pii_redactor()
        trace_id, span_id = get_current_trace_context()
        record: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "severity": logging.getLevelName(level),
            "logger": self._name,
            "event": event,
            **kwargs,
        }
        if trace_id:
            record["trace_id"] = trace_id
            record["span_id"] = span_id
        scrubbed = redactor.redact_payload(record)
        self._logger.log(level, json.dumps(scrubbed, default=str, sort_keys=True))

    def debug(self, event: str, **kwargs: Any) -> None:
        self._emit(logging.DEBUG, event, **kwargs)

    def info(self, event: str, **kwargs: Any) -> None:
        self._emit(logging.INFO, event, **kwargs)

    def warning(self, event: str, **kwargs: Any) -> None:
        self._emit(logging.WARNING, event, **kwargs)

    def error(self, event: str, **kwargs: Any) -> None:
        self._emit(logging.ERROR, event, **kwargs)


def configure_structured_logging(level: str | None = None) -> None:
    """Configure application-wide structured JSON logging."""
    global _LOGGING_CONFIGURED
    if _LOGGING_CONFIGURED:
        return

    log_level_name = (level or settings.log_level).upper()
    numeric_level = getattr(logging, log_level_name, logging.INFO)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(numeric_level)

    if _STRUCTLOG_AVAILABLE:
        structlog.configure(
            processors=[
                structlog.stdlib.add_log_level,
                structlog.stdlib.add_logger_name,
                structlog.processors.TimeStamper(fmt="iso", utc=True),
                _inject_trace_context,
                _redact_pii_processor,
                structlog.processors.StackInfoRenderer(),
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
            logger_factory=structlog.stdlib.LoggerFactory(),
            wrapper_class=structlog.stdlib.BoundLogger,
            cache_logger_on_first_use=True,
        )

    _LOGGING_CONFIGURED = True


def get_logger(name: str = "tripcraft") -> Any:
    """Return a structured JSON logger bound to `name`."""
    configure_structured_logging()
    if _STRUCTLOG_AVAILABLE:
        return structlog.get_logger(name)
    return _StdlibJsonLoggerAdapter(name)
