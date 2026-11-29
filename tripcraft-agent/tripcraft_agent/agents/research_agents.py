"""Parallel research sub-agents for concurrent flight, hotel, and guide retrieval."""

from __future__ import annotations

from google.adk.agents import LlmAgent, ParallelAgent

from tripcraft_agent.config import TaskCategory, TripCraftSettings, settings
from tripcraft_agent.prompts.instructions import (
    DESTINATION_GUIDE_INSTRUCTION,
    FLIGHT_RESEARCH_INSTRUCTION,
    HOTEL_RESEARCH_INSTRUCTION,
    TRIPCRAFT_STATIC_CONSTITUTION,
)
from tripcraft_agent.tools.destination_tools import search_curated_destination_guides
from tripcraft_agent.tools.flight_tools import (
    search_direct_and_connecting_flights,
    verify_flight_fare_rules,
)
from tripcraft_agent.tools.hotel_tools import (
    check_hotel_cancellation_policy,
    search_boutique_and_chain_hotels,
)


def build_parallel_research_agent(cfg: TripCraftSettings | None = None) -> ParallelAgent:
    """Build the `ParallelAgent` executing flight, hotel, and guide lookups concurrently.

    All three research workers run on the fast model tier (`gemini-2.5-flash`) for low
    latency and write structured summaries to distinct `session.state` keys via `output_key`.
    """
    active = cfg or settings
    router = active.model_router

    flight_research_agent = LlmAgent(
        name="flight_research_agent",
        model=router.model_for_task(TaskCategory.FLIGHT_RESEARCH),
        description=(
            "Searches direct and connecting flights between IATA airports and verifies "
            "fare, baggage, and refund rules."
        ),
        static_instruction=TRIPCRAFT_STATIC_CONSTITUTION,
        instruction=FLIGHT_RESEARCH_INSTRUCTION,
        tools=[
            search_direct_and_connecting_flights,
            verify_flight_fare_rules,
        ],
        output_key="flight_research_notes",
    )

    hotel_research_agent = LlmAgent(
        name="hotel_research_agent",
        model=router.model_for_task(TaskCategory.HOTEL_RESEARCH),
        description=(
            "Searches boutique, ryokan, eco, and chain hotels across destination cities "
            "and checks deposit and cancellation policies."
        ),
        static_instruction=TRIPCRAFT_STATIC_CONSTITUTION,
        instruction=HOTEL_RESEARCH_INSTRUCTION,
        tools=[
            search_boutique_and_chain_hotels,
            check_hotel_cancellation_policy,
        ],
        output_key="hotel_research_notes",
    )

    destination_guide_agent = LlmAgent(
        name="destination_guide_agent",
        model=router.model_for_task(TaskCategory.DESTINATION_RAG),
        description=(
            "Retrieves curated inter-city transit, dining, cultural, and pacing tips "
            "from the persistent destination vector store."
        ),
        static_instruction=TRIPCRAFT_STATIC_CONSTITUTION,
        instruction=DESTINATION_GUIDE_INSTRUCTION,
        tools=[search_curated_destination_guides],
        output_key="destination_guide_notes",
    )

    return ParallelAgent(
        name="parallel_travel_research",
        description=(
            "Concurrently gathers verified flights, hotels, and destination guides "
            "to minimize end-to-end trip planning latency."
        ),
        sub_agents=[
            flight_research_agent,
            hotel_research_agent,
            destination_guide_agent,
        ],
    )
