"""ADK BasePlugin capturing explicit Intent (before) vs. Outcome (after) logs and OTel spans."""

from __future__ import annotations

import time
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.plugins import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from tripcraft_agent.models.schemas import GuidedToolError
from tripcraft_agent.observability.logging_config import get_logger
from tripcraft_agent.observability.pii_redactor import get_pii_redactor
from tripcraft_agent.observability.tracing import get_tracer

logger = get_logger("tripcraft.observability.plugin")


class ObservabilityAndIntentPlugin(BasePlugin):
    """Global ADK plugin recording agent/tool intent before execution and actual outcome after.

    Every tool invocation produces a paired `tool_intent` (before) and `tool_outcome`
    (after) structured JSON log record plus a linked OpenTelemetry span measuring
    end-to-end latency and detecting mismatches between intended and actual results.
    """

    def __init__(self) -> None:
        super().__init__(name="tripcraft_observability_and_intent_plugin")
        self._tool_timers: dict[str, float] = {}
        self._tool_spans: dict[str, Any] = {}
        self._agent_timers: dict[str, float] = {}
        self._agent_spans: dict[str, Any] = {}
        self._redactor = get_pii_redactor()

    @staticmethod
    def _tool_key(tool: BaseTool, tool_context: ToolContext) -> str:
        invocation_id = getattr(tool_context, "invocation_id", "unknown")
        call_id = getattr(tool_context, "function_call_id", "default")
        return f"{invocation_id}:{tool.name}:{call_id}"

    @staticmethod
    def _agent_key(agent: BaseAgent, callback_context: CallbackContext) -> str:
        invocation_id = getattr(callback_context, "invocation_id", "unknown")
        return f"{invocation_id}:{agent.name}"

    async def before_agent_callback(
        self,
        *,
        agent: BaseAgent,
        callback_context: CallbackContext,
    ) -> types.Content | None:
        """Log agent execution intent and open an OpenTelemetry span."""
        key = self._agent_key(agent, callback_context)
        self._agent_timers[key] = time.perf_counter()

        tracer = get_tracer("tripcraft.agent")
        if tracer is not None:
            span = tracer.start_span(
                f"tripcraft.agent.{agent.name}",
                attributes={
                    "agent.name": agent.name,
                    "agent.invocation_id": str(
                        getattr(callback_context, "invocation_id", "unknown")
                    ),
                },
            )
            self._agent_spans[key] = span

        logger.info(
            "agent_intent",
            phase="before_agent",
            intended_agent=agent.name,
            invocation_id=str(getattr(callback_context, "invocation_id", "unknown")),
            agent_description=getattr(agent, "description", "")[:160],
        )
        return None

    async def after_agent_callback(
        self,
        *,
        agent: BaseAgent,
        callback_context: CallbackContext,
    ) -> types.Content | None:
        """Log agent completion outcome, latency, and close the OpenTelemetry span."""
        key = self._agent_key(agent, callback_context)
        started = self._agent_timers.pop(key, None)
        latency_ms = round((time.perf_counter() - started) * 1000, 2) if started else 0.0

        span = self._agent_spans.pop(key, None)
        if span is not None:
            span.set_attribute("agent.latency_ms", latency_ms)
            span.set_attribute("agent.outcome_status", "completed")
            span.end()

        logger.info(
            "agent_outcome",
            phase="after_agent",
            agent_name=agent.name,
            invocation_id=str(getattr(callback_context, "invocation_id", "unknown")),
            actual_status="completed",
            latency_ms=latency_ms,
        )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Capture the agent's INTENDED tool action and PII-scrubbed arguments before execution."""
        key = self._tool_key(tool, tool_context)
        self._tool_timers[key] = time.perf_counter()
        scrubbed_args = self._redactor.redact_payload(tool_args)

        tracer = get_tracer("tripcraft.tool")
        if tracer is not None:
            span = tracer.start_span(
                f"tripcraft.tool.{tool.name}",
                attributes={
                    "tool.name": tool.name,
                    "tool.agent_name": str(getattr(tool_context, "agent_name", "unknown")),
                    "tool.arg_keys": ",".join(sorted(tool_args.keys())),
                },
            )
            self._tool_spans[key] = span

        logger.info(
            "tool_intent",
            phase="before_tool",
            agent_name=str(getattr(tool_context, "agent_name", "unknown")),
            intended_tool=tool.name,
            scrubbed_args=scrubbed_args,
            invocation_id=str(getattr(tool_context, "invocation_id", "unknown")),
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: Any,
    ) -> dict[str, Any] | None:
        """Capture the ACTUAL tool outcome, compare against intent, and close the OTel span."""
        del tool_args
        key = self._tool_key(tool, tool_context)
        started = self._tool_timers.pop(key, None)
        latency_ms = round((time.perf_counter() - started) * 1000, 2) if started else 0.0

        actual_status = "success"
        error_code: str | None = None
        if isinstance(result, dict):
            actual_status = str(result.get("status", "success"))
            if actual_status == "error":
                error_code = str(result.get("error_code", "UNKNOWN_TOOL_ERROR"))

        intent_matched_outcome = actual_status in {"success", "confirmed", "cancelled", "queued_async", "approved_and_exited"}

        span = self._tool_spans.pop(key, None)
        if span is not None:
            span.set_attribute("tool.actual_status", actual_status)
            span.set_attribute("tool.intent_outcome_match", intent_matched_outcome)
            span.set_attribute("tool.latency_ms", latency_ms)
            if error_code:
                span.set_attribute("tool.error_code", error_code)
            span.end()

        logger.info(
            "tool_outcome",
            phase="after_tool",
            agent_name=str(getattr(tool_context, "agent_name", "unknown")),
            tool_name=tool.name,
            actual_status=actual_status,
            error_code=error_code,
            intent_outcome_match=intent_matched_outcome,
            latency_ms=latency_ms,
            invocation_id=str(getattr(tool_context, "invocation_id", "unknown")),
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Record unexpected tool exceptions and convert them into a guided recovery payload."""
        del tool_args
        key = self._tool_key(tool, tool_context)
        started = self._tool_timers.pop(key, None)
        latency_ms = round((time.perf_counter() - started) * 1000, 2) if started else 0.0

        span = self._tool_spans.pop(key, None)
        if span is not None:
            span.record_exception(error)
            span.set_attribute("tool.actual_status", "exception")
            span.set_attribute("tool.latency_ms", latency_ms)
            span.end()

        logger.error(
            "tool_outcome",
            phase="on_tool_error",
            agent_name=str(getattr(tool_context, "agent_name", "unknown")),
            tool_name=tool.name,
            actual_status="exception",
            intent_outcome_match=False,
            error_type=type(error).__name__,
            error_message=self._redactor.redact_text(str(error)),
            latency_ms=latency_ms,
        )
        return GuidedToolError(
            error_code="UNEXPECTED_TOOL_EXCEPTION",
            message=f"Tool '{tool.name}' encountered an internal error ({type(error).__name__}).",
            recovery_instructions=(
                "Inform the traveler clearly that this lookup failed temporarily, "
                "re-check the parameters, or suggest an alternative tool."
            ),
        ).model_dump()
