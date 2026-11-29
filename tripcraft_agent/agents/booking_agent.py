"""Specialist booking execution agent protected by ADK Human-in-the-Loop hooks."""

from __future__ import annotations

from google.adk.agents import LlmAgent

from tripcraft_agent.config import TaskCategory, TripCraftSettings, settings
from tripcraft_agent.prompts.instructions import (
    BOOKING_EXECUTION_INSTRUCTION,
    TRIPCRAFT_STATIC_CONSTITUTION,
)
from tripcraft_agent.tools.booking_tools import (
    cancel_confirmed_reservation_tool,
    charge_hotel_booking_deposit_tool,
    reserve_flight_itinerary_tool,
)
from tripcraft_agent.tools.flight_tools import verify_flight_fare_rules
from tripcraft_agent.tools.hotel_tools import check_hotel_cancellation_policy


def build_booking_execution_agent(cfg: TripCraftSettings | None = None) -> LlmAgent:
    """Build the specialist agent handling HITL-gated bookings and cancellations."""
    active = cfg or settings
    return LlmAgent(
        name="booking_execution_agent",
        model=active.model_router.model_for_task(TaskCategory.BOOKING_EXECUTION),
        description=(
            "Executes synthetic flight reservations, hotel booking deposits, and "
            "reservation cancellations with mandatory Human-in-the-Loop confirmation."
        ),
        static_instruction=TRIPCRAFT_STATIC_CONSTITUTION,
        instruction=BOOKING_EXECUTION_INSTRUCTION,
        tools=[
            verify_flight_fare_rules,
            check_hotel_cancellation_policy,
            reserve_flight_itinerary_tool,
            charge_hotel_booking_deposit_tool,
            cancel_confirmed_reservation_tool,
        ],
    )
