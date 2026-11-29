"""Top-level ADK application entry point for TripCraft.

Exposes both `root_agent` and `app` for seamless execution via `adk web`, `adk run`,
`adk api_server`, `adk eval`, `adk deploy cloud_run`, and `adk deploy agent_engine`.

Wires together:
- Multi-Agent Coordinator + Parallel/Sequential/Loop orchestration (`agents/`)
- Strategic Gemini Flash / Pro model routing (`config.py`)
- ADK `EventsCompactionConfig` + `ContextCacheConfig` for context bloat & cost control
- ADK `ResumabilityConfig(is_resumable=True)` enabling Human-in-the-Loop pauses
- Non-blocking async memory consolidation (`after_agent_callback`) + `preload_memory`
- App-wide Guardrails (`TripCraftPolicyGuardrailPlugin` + optional `ModelArmorPlugin`)
- App-wide Structured JSON Intent-vs-Outcome logging & OpenTelemetry tracing
"""

from __future__ import annotations

from google.adk.agents import LlmAgent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps import App, ResumabilityConfig
from google.adk.apps.app import EventsCompactionConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.models import Gemini
from google.adk.plugins import BasePlugin
from google.adk.tools import preload_memory

from tripcraft_agent.agents import (
    build_booking_execution_agent,
    build_itinerary_planning_pipeline,
)
from tripcraft_agent.config import TaskCategory, TripCraftSettings, settings
from tripcraft_agent.memory.async_memory import schedule_post_turn_memory_consolidation
from tripcraft_agent.observability.logging_config import configure_structured_logging
from tripcraft_agent.observability.telemetry_plugin import ObservabilityAndIntentPlugin
from tripcraft_agent.observability.tracing import setup_tracing
from tripcraft_agent.plugins.guardrail_plugin import (
    TripCraftPolicyGuardrailPlugin,
    build_model_armor_plugin,
)
from tripcraft_agent.prompts.instructions import (
    COORDINATOR_INSTRUCTION,
    TRIPCRAFT_STATIC_CONSTITUTION,
)
from tripcraft_agent.tools.booking_tools import save_traveler_preference_memory


def build_root_agent(cfg: TripCraftSettings | None = None) -> LlmAgent:
    """Build the TripCraft Concierge Coordinator and its full multi-agent hierarchy."""
    active = cfg or settings
    itinerary_pipeline = build_itinerary_planning_pipeline(active)
    booking_agent = build_booking_execution_agent(active)

    return LlmAgent(
        name="tripcraft_concierge_coordinator",
        model=active.model_router.model_for_task(TaskCategory.TRIAGE_COORDINATOR),
        description=(
            "Root travel concierge coordinator that remembers preferences across trips, "
            "delegates multi-city itinerary planning to the parallel/sequential/loop "
            "pipeline, and routes paid reservations to the HITL-guarded booking agent."
        ),
        static_instruction=TRIPCRAFT_STATIC_CONSTITUTION,
        instruction=COORDINATOR_INSTRUCTION,
        tools=[
            preload_memory,
            save_traveler_preference_memory,
        ],
        sub_agents=[
            itinerary_pipeline,
            booking_agent,
        ],
        after_agent_callback=schedule_post_turn_memory_consolidation,
    )


def build_tripcraft_app(cfg: TripCraftSettings | None = None) -> App:
    """Build the top-level ADK `App` with compaction, caching, resumability, and plugins."""
    active = cfg or settings
    active.ensure_data_dirs()
    active.bootstrap_api_credentials()
    configure_structured_logging(active.log_level)
    setup_tracing(active)

    coordinator = build_root_agent(active)

    plugins: list[BasePlugin] = [
        TripCraftPolicyGuardrailPlugin(cfg=active),
        ObservabilityAndIntentPlugin(),
    ]
    model_armor_plugin = build_model_armor_plugin(active)
    if model_armor_plugin is not None:
        plugins.append(model_armor_plugin)

    compaction_summarizer = LlmEventSummarizer(
        llm=Gemini(
            model=active.model_router.model_for_task(TaskCategory.HISTORY_COMPACTION)
        )
    )

    return App(
        name="tripcraft_agent",
        root_agent=coordinator,
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=active.compaction_interval,
            overlap_size=active.compaction_overlap_size,
            summarizer=compaction_summarizer,
        ),
        context_cache_config=ContextCacheConfig(
            min_tokens=active.context_cache_min_tokens,
            ttl_seconds=active.context_cache_ttl_seconds,
            cache_intervals=5,
        ),
        resumability_config=ResumabilityConfig(is_resumable=True),
        plugins=plugins,
    )


# Standard ADK discovery symbols (`adk web`, `adk run`, `adk eval`, `adk deploy`)
app = build_tripcraft_app(settings)
root_agent = app.root_agent
