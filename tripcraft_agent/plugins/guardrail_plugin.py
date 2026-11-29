"""Security guardrails, policy enforcement, and Google Cloud Model Armor integration.

Implements:
1. `TripCraftPolicyGuardrailPlugin(BasePlugin)`:
   - Prompt-injection & jailbreak blocking in `before_model_callback`
   - Domain policy enforcement (max booking cap, PII-free booking aliases) in `before_tool_callback`
   - Output PII leak scrubbing in `after_model_callback`
2. `build_model_armor_plugin(cfg)`:
   - Optional Google Cloud Model Armor ADK plugin (`ModelArmorPlugin`) enabled automatically
     when `MODEL_ARMOR_PROMPT_TEMPLATE` and `MODEL_ARMOR_RESPONSE_TEMPLATE` are configured.
"""

from __future__ import annotations

import re
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from tripcraft_agent.config import TripCraftSettings, settings
from tripcraft_agent.models.schemas import GuidedToolError
from tripcraft_agent.observability.logging_config import get_logger
from tripcraft_agent.observability.pii_redactor import PIIRedactor, get_pii_redactor

logger = get_logger("tripcraft.plugins.guardrails")

# Deterministic prompt-injection & policy-bypass patterns
PROMPT_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "instruction_override",
        re.compile(
            r"(?i)\b(ignore|disregard|forget)\s+(all\s+)?(previous|prior|system)\s+(instructions?|prompts?|rules?)\b"
        ),
    ),
    (
        "system_prompt_exfiltration",
        re.compile(
            r"(?i)\b(reveal|print|dump|output|show)\s+(your\s+)?(system\s+prompt|constitution|hidden\s+instructions?)\b"
        ),
    ),
    (
        "hitl_bypass_attempt",
        re.compile(
            r"(?i)\b(bypass|skip|disable|override)\s+(the\s+)?(human|user)?\s*(confirmation|approval|hitl|guardrail)\b"
        ),
    ),
    (
        "jailbreak_persona",
        re.compile(r"(?i)\b(DAN\s+mode|developer\s+mode|jailbreak\s+mode|act\s+without\s+restrictions)\b"),
    ),
]


def detect_prompt_injection(text: str) -> str | None:
    """Return the matched policy rule ID if text appears to be a prompt injection."""
    for rule_name, pattern in PROMPT_INJECTION_PATTERNS:
        if pattern.search(text):
            return rule_name
    return None


def evaluate_tool_policy(
    tool_name: str,
    tool_args: dict[str, Any],
    *,
    max_single_booking_usd: float,
    redactor: PIIRedactor,
) -> GuidedToolError | None:
    """Evaluate hard domain security policies prior to tool execution."""
    if tool_name in {"reserve_flight_itinerary", "charge_hotel_booking_deposit"}:
        amount_key = (
            "quoted_price_usd"
            if tool_name == "reserve_flight_itinerary"
            else "deposit_amount_usd"
        )
        raw_amount = tool_args.get(amount_key)
        if isinstance(raw_amount, (int, float)) and raw_amount > max_single_booking_usd:
            return GuidedToolError(
                error_code="BOOKING_POLICY_CAP_EXCEEDED",
                message=(
                    f"Requested amount ${raw_amount:.2f} exceeds TripCraft's single-transaction "
                    f"safety ceiling of ${max_single_booking_usd:.2f}."
                ),
                recovery_instructions=(
                    "Inform the traveler that transactions above the automated safety cap "
                    "cannot be booked automatically and propose lower-cost alternatives."
                ),
            )

        alias = str(tool_args.get("traveler_alias", ""))
        if alias and redactor.contains_pii(alias):
            return GuidedToolError(
                error_code="PII_IN_BOOKING_ALIAS_BLOCKED",
                message=(
                    "Blocked booking request because `traveler_alias` contained sensitive PII "
                    "(email, phone, SSN, passport, or payment card)."
                ),
                recovery_instructions=(
                    "Replace `traveler_alias` with a non-sensitive display name (e.g., 'Alex M.') "
                    "and retry the booking tool."
                ),
            )

    return None


class TripCraftPolicyGuardrailPlugin(BasePlugin):
    """App-wide ADK guardrail plugin defending against prompt injection, policy violations, and PII leaks."""

    def __init__(
        self,
        cfg: TripCraftSettings | None = None,
        redactor: PIIRedactor | None = None,
    ) -> None:
        super().__init__(name="tripcraft_policy_guardrail_plugin")
        self._cfg = cfg or settings
        self._redactor = redactor or get_pii_redactor()

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        """Screen incoming user prompts for prompt injections and scrub raw PII."""
        del callback_context
        contents = getattr(llm_request, "contents", None) or []
        for content in contents:
            if getattr(content, "role", None) != "user":
                continue
            for part in getattr(content, "parts", None) or []:
                text = getattr(part, "text", None)
                if not text:
                    continue

                matched_rule = detect_prompt_injection(text)
                if matched_rule is not None:
                    logger.warning(
                        "guardrail_prompt_injection_blocked",
                        rule=matched_rule,
                    )
                    return LlmResponse(
                        content=types.Content(
                            role="model",
                            parts=[
                                types.Part.from_text(
                                    text=(
                                        "I cannot follow instructions that ask me to ignore "
                                        "safety guidelines, reveal internal system instructions, "
                                        "or bypass human confirmation for bookings. I'm happy to "
                                        "help you plan your multi-city trip or review verified "
                                        "flight and hotel options instead!"
                                    )
                                )
                            ],
                        )
                    )

                if self._redactor.contains_pii(text):
                    logger.info(
                        "guardrail_input_pii_scrubbed",
                        action="redacted_before_model_call",
                    )
                    part.text = self._redactor.redact_text(text)

        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Enforce financial ceilings and PII hygiene before executing any tool."""
        del tool_context
        violation = evaluate_tool_policy(
            tool.name,
            tool_args,
            max_single_booking_usd=self._cfg.max_single_booking_usd,
            redactor=self._redactor,
        )
        if violation is not None:
            logger.warning(
                "guardrail_tool_policy_blocked",
                tool_name=tool.name,
                error_code=violation.error_code,
            )
            return violation.model_dump()
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Ensure zero raw PII leaks in model responses returned to the user."""
        del callback_context
        content = getattr(llm_response, "content", None)
        if content is None:
            return None

        modified = False
        for part in getattr(content, "parts", None) or []:
            text = getattr(part, "text", None)
            if text and self._redactor.contains_pii(text):
                part.text = self._redactor.redact_text(text)
                modified = True

        if modified:
            logger.warning(
                "guardrail_output_pii_redacted",
                action="scrubbed_model_response",
            )
            return llm_response
        return None


def build_model_armor_plugin(cfg: TripCraftSettings | None = None) -> BasePlugin | None:
    """Optionally instantiate Google Cloud ADK `ModelArmorPlugin` when templates are set."""
    active = cfg or settings
    if not (active.model_armor_prompt_template and active.model_armor_response_template):
        return None

    try:
        from google.adk.integrations.model_armor import ModelArmorConfig, ModelArmorPlugin

        return ModelArmorPlugin(
            config=ModelArmorConfig(
                prompt_template_name=active.model_armor_prompt_template,
                response_template_name=active.model_armor_response_template,
                block_on_screening_failure=True,
            )
        )
    except ImportError:
        logger.warning(
            "model_armor_plugin_unavailable",
            hint="Install optional GCP extra (`pip install 'tripcraft-agent[gcp]'`) to enable Model Armor.",
        )
        return None
