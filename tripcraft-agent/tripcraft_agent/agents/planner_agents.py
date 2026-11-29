"""Sequential planning pipeline with Gemini Pro architect, self-eval critic loop, and schema formatter.

Architecture:
    SequentialAgent(`itinerary_planning_pipeline`)
    ├── ParallelAgent(`parallel_travel_research`)  [Gemini Flash x3]
    ├── LoopAgent(`itinerary_refinement_loop`, max_iterations=2)
    │   ├── LlmAgent(`itinerary_architect_agent`)  [Gemini Pro — deep multi-city reasoning]
    │   ├── LlmAgent(`itinerary_self_eval_critic`) [Gemini Flash — strict `ItineraryAuditVerdict` schema]
    │   └── LlmAgent(`itinerary_loop_gatekeeper`)  [Gemini Flash — calls `approve_itinerary_and_exit_loop`]
    └── LlmAgent(`itinerary_formatter_agent`)      [Gemini Flash — strict `TripItineraryPlan` schema]

Decoupling tool-calling agents (`itinerary_architect_agent`, `itinerary_loop_gatekeeper`)
from structured `output_schema` agents (`itinerary_self_eval_critic`, `itinerary_formatter_agent`)
follows the ADK Worker-Formatter pattern for 100% reliability across Gemini API & Vertex AI.
"""

from __future__ import annotations

from google.adk.agents import LlmAgent, LoopAgent, SequentialAgent

from tripcraft_agent.agents.research_agents import build_parallel_research_agent
from tripcraft_agent.config import TaskCategory, TripCraftSettings, settings
from tripcraft_agent.models.schemas import ItineraryAuditVerdict, TripItineraryPlan
from tripcraft_agent.prompts.instructions import (
    ITINERARY_ARCHITECT_INSTRUCTION,
    ITINERARY_FORMATTER_INSTRUCTION,
    LOOP_GATEKEEPER_INSTRUCTION,
    SELF_EVAL_CRITIC_INSTRUCTION,
    TRIPCRAFT_STATIC_CONSTITUTION,
)
from tripcraft_agent.tools.booking_tools import approve_itinerary_and_exit_loop
from tripcraft_agent.tools.destination_tools import calculate_multi_city_trip_budget


def build_itinerary_planning_pipeline(
    cfg: TripCraftSettings | None = None,
) -> SequentialAgent:
    """Build the multi-stage Sequential + Parallel + Loop itinerary planning workflow."""
    active = cfg or settings
    router = active.model_router

    parallel_research = build_parallel_research_agent(active)

    # Strategic Model Routing: Gemini Pro reserved for multi-constraint itinerary synthesis
    itinerary_architect_agent = LlmAgent(
        name="itinerary_architect_agent",
        model=router.model_for_task(TaskCategory.ITINERARY_PLANNING),
        description=(
            "Synthesizes multi-city flight legs, hotels, rail transfers, and traveler "
            "preferences into a realistic, budget-verified draft itinerary using Gemini Pro."
        ),
        static_instruction=TRIPCRAFT_STATIC_CONSTITUTION,
        instruction=ITINERARY_ARCHITECT_INSTRUCTION,
        tools=[calculate_multi_city_trip_budget],
        output_key="draft_itinerary",
    )

    # Self-Evaluation Guardrail: audits grounding, budget, logistics, and PII hygiene
    itinerary_self_eval_critic = LlmAgent(
        name="itinerary_self_eval_critic",
        model=router.model_for_task(TaskCategory.SELF_EVAL_CRITIC),
        description=(
            "Independently audits draft itineraries for budget compliance, grounded catalog "
            "IDs, feasible logistics, and zero PII leakage using a strict JSON verdict schema."
        ),
        static_instruction=TRIPCRAFT_STATIC_CONSTITUTION,
        instruction=SELF_EVAL_CRITIC_INSTRUCTION,
        output_schema=ItineraryAuditVerdict,
        output_key="critic_audit_verdict",
    )

    # Gatekeeper triggers LoopAgent escalation exit once critic approves
    itinerary_loop_gatekeeper = LlmAgent(
        name="itinerary_loop_gatekeeper",
        model=router.model_for_task(TaskCategory.LOOP_GATEKEEPER),
        description=(
            "Evaluates `critic_audit_verdict` and escalates out of the refinement loop "
            "immediately when approved."
        ),
        instruction=LOOP_GATEKEEPER_INSTRUCTION,
        tools=[approve_itinerary_and_exit_loop],
    )

    itinerary_refinement_loop = LoopAgent(
        name="itinerary_refinement_loop",
        description=(
            "Iterative Architect -> Self-Eval Critic -> Gatekeeper refinement loop "
            "bounded to at most 2 passes."
        ),
        sub_agents=[
            itinerary_architect_agent,
            itinerary_self_eval_critic,
            itinerary_loop_gatekeeper,
        ],
        max_iterations=2,
    )

    # Dedicated Formatter Agent enforces strict TripItineraryPlan JSON schema
    itinerary_formatter_agent = LlmAgent(
        name="itinerary_formatter_agent",
        model=router.model_for_task(TaskCategory.STRUCTURED_FORMATTING),
        description=(
            "Formats the critic-approved itinerary into the strict `TripItineraryPlan` "
            "JSON schema for downstream apps and traveler presentation."
        ),
        instruction=ITINERARY_FORMATTER_INSTRUCTION,
        output_schema=TripItineraryPlan,
        output_key="structured_itinerary",
    )

    return SequentialAgent(
        name="itinerary_planning_pipeline",
        description=(
            "End-to-end multi-city trip planning pipeline: concurrent research -> "
            "Gemini Pro itinerary synthesis with self-evaluation loop -> strict schema formatting."
        ),
        sub_agents=[
            parallel_research,
            itinerary_refinement_loop,
            itinerary_formatter_agent,
        ],
    )
