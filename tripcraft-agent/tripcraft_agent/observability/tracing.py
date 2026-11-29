"""OpenTelemetry distributed tracing setup for TripCraft.

Links every user request across Coordinator -> Parallel/Sequential sub-agents ->
Tool executions -> Async memory consolidation -> DLP redaction via W3C TraceContext.
Supports Google Cloud Trace (`CloudTraceSpanExporter`), OTLP, and local console modes.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from tripcraft_agent.config import TripCraftSettings, settings

try:
    from opentelemetry import trace as otel_trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
        ConsoleSpanExporter,
        SimpleSpanProcessor,
    )

    _OTEL_AVAILABLE = True
except ImportError:
    otel_trace = None  # type: ignore[assignment]
    _OTEL_AVAILABLE = False

_TRACING_INITIALIZED = False


class _NoOpSpan:
    """Lightweight fallback span when OpenTelemetry SDK is unavailable in minimal envs."""

    def set_attribute(self, key: str, value: Any) -> None:
        del key, value

    def record_exception(self, exc: BaseException) -> None:
        del exc


def setup_tracing(cfg: TripCraftSettings | None = None) -> Any:
    """Initialize global OpenTelemetry `TracerProvider` for TripCraft and ADK.

    Ensures `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS` defaults to `"false"` so raw
    user prompts containing PII are never exported verbatim to trace backends.
    """
    global _TRACING_INITIALIZED
    active = cfg or settings

    os.environ.setdefault("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS", "false")

    if not _OTEL_AVAILABLE:
        return None
    if _TRACING_INITIALIZED:
        return otel_trace.get_tracer_provider()

    resource = Resource.create(
        {
            "service.name": "tripcraft-agent",
            "service.version": "0.1.0",
            "deployment.environment": active.env,
        }
    )
    provider = TracerProvider(resource=resource)
    mode = active.otel_exporter_mode.strip().lower()

    if mode == "cloud_trace" and active.gcp_project:
        from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

        exporter = CloudTraceSpanExporter(project_id=active.gcp_project)
        provider.add_span_processor(BatchSpanProcessor(exporter))
    elif mode == "otlp":
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    elif mode == "console":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    # mode == "noop": keeps provider active for span IDs without stdout noise

    otel_trace.set_tracer_provider(provider)
    _TRACING_INITIALIZED = True
    return provider


def get_tracer(name: str = "tripcraft") -> Any:
    """Return an OpenTelemetry tracer (or None in minimal fallback mode)."""
    if not _OTEL_AVAILABLE:
        return None
    return otel_trace.get_tracer(name)


def get_current_trace_context() -> tuple[str | None, str | None]:
    """Return the active `(trace_id, span_id)` hex strings for log-trace correlation."""
    if not _OTEL_AVAILABLE:
        return None, None
    span = otel_trace.get_current_span()
    if span is None:
        return None, None
    ctx = span.get_span_context()
    if ctx is None or not ctx.is_valid:
        return None, None
    return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"


@contextmanager
def start_span(
    span_name: str,
    attributes: dict[str, Any] | None = None,
) -> Iterator[Any]:
    """Context manager creating a linked OpenTelemetry child span."""
    if not _OTEL_AVAILABLE:
        yield _NoOpSpan()
        return

    tracer = get_tracer("tripcraft")
    with tracer.start_as_current_span(span_name) as span:
        if attributes:
            for key, value in attributes.items():
                if value is not None:
                    span.set_attribute(key, value)
        yield span
