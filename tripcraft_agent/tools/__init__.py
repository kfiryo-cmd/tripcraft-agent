"""Domain-specific, schema-validated tools for TripCraft agents."""

from tripcraft_agent.tools.booking_tools import (
    approve_itinerary_and_exit_loop,
    cancel_confirmed_reservation,
    cancel_confirmed_reservation_tool,
    charge_hotel_booking_deposit,
    charge_hotel_booking_deposit_tool,
    requires_hotel_deposit_confirmation,
    reserve_flight_itinerary,
    reserve_flight_itinerary_tool,
    save_traveler_preference_memory,
)
from tripcraft_agent.tools.destination_tools import (
    calculate_multi_city_trip_budget,
    search_curated_destination_guides,
)
from tripcraft_agent.tools.flight_tools import (
    search_direct_and_connecting_flights,
    verify_flight_fare_rules,
)
from tripcraft_agent.tools.hotel_tools import (
    check_hotel_cancellation_policy,
    search_boutique_and_chain_hotels,
)

__all__ = [
    "approve_itinerary_and_exit_loop",
    "calculate_multi_city_trip_budget",
    "cancel_confirmed_reservation",
    "cancel_confirmed_reservation_tool",
    "charge_hotel_booking_deposit",
    "charge_hotel_booking_deposit_tool",
    "check_hotel_cancellation_policy",
    "requires_hotel_deposit_confirmation",
    "reserve_flight_itinerary",
    "reserve_flight_itinerary_tool",
    "save_traveler_preference_memory",
    "search_boutique_and_chain_hotels",
    "search_curated_destination_guides",
    "search_direct_and_connecting_flights",
    "verify_flight_fare_rules",
]
