"""Unit tests for Tool & Interface Design: naming, docstrings, strict schemas, and guided errors."""

from __future__ import annotations

import inspect

import pytest
from pydantic import ValidationError

from tripcraft_agent.models.schemas import (
    FlightReservationInput,
    FlightSearchInput,
    HotelSearchInput,
    ItineraryAuditVerdict,
    TripItineraryPlan,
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

ALL_CORE_TOOL_FUNCTIONS = [
    search_direct_and_connecting_flights,
    verify_flight_fare_rules,
    search_boutique_and_chain_hotels,
    check_hotel_cancellation_policy,
    search_curated_destination_guides,
    calculate_multi_city_trip_budget,
]


def test_all_tools_have_descriptive_verb_noun_names() -> None:
    """Every tool must use a specific snake_case verb-noun name (>=3 words)."""
    vague_names = {"search", "book", "update", "get_info", "run", "query"}
    for fn in ALL_CORE_TOOL_FUNCTIONS:
        assert fn.__name__ not in vague_names
        assert len(fn.__name__.split("_")) >= 3


def test_all_tools_have_comprehensive_docstrings_covering_parameters() -> None:
    """Every tool docstring must describe its purpose, all parameters, and return contract."""
    for fn in ALL_CORE_TOOL_FUNCTIONS:
        doc = inspect.getdoc(fn)
        assert doc is not None and len(doc) >= 120
        assert "Args:" in doc
        assert "Returns:" in doc
        for param_name in inspect.signature(fn).parameters:
            if param_name == "tool_context":
                continue
            assert param_name in doc, f"Parameter '{param_name}' missing from {fn.__name__} docstring."


def test_strict_pydantic_schemas_reject_unknown_fields_and_invalid_values() -> None:
    """Input schemas enforce `extra='forbid'` and domain invariants."""
    with pytest.raises(ValidationError):
        FlightSearchInput(
            origin_iata="SFO",
            destination_iata="HND",
            departure_date="2026-05-10",
            unexpected_extra_field="boom",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        FlightSearchInput(
            origin_iata="SFO",
            destination_iata="SFO",
            departure_date="2026-05-10",
        )

    with pytest.raises(ValidationError):
        HotelSearchInput(
            city="Tokyo",
            check_in_date="2026-05-14",
            check_out_date="2026-05-10",
        )

    with pytest.raises(ValidationError):
        FlightReservationInput(
            flight_id="INVALID",
            departure_date="2026-05-10",
            traveler_alias="Alex",
            quoted_price_usd=780.0,
        )


def test_flight_tool_returns_guided_recovery_on_city_name_instead_of_iata() -> None:
    """Passing 'Tokyo' instead of an IATA code returns actionable recovery guidance."""
    result = search_direct_and_connecting_flights(
        origin_iata="SFO",
        destination_iata="Tokyo",
        departure_date="2026-05-10",
    )
    assert result["status"] == "error"
    assert result["error_code"] == "INVALID_DESTINATION_IATA"
    assert "HND" in result["suggested_alternatives"]
    assert "NRT" in result["suggested_alternatives"]
    assert "retry" in result["recovery_instructions"].lower()


def test_flight_search_and_fare_rules_success() -> None:
    """Valid flight search and fare-rule verification return validated structured records."""
    res = search_direct_and_connecting_flights(
        origin_iata="SFO",
        destination_iata="HND",
        departure_date="2026-05-10",
        cabin_class="economy",
        direct_only=True,
    )
    assert res["status"] == "success"
    assert len(res["flights"]) == 1
    assert res["flights"][0]["flight_id"] == "TC-801"

    rules = verify_flight_fare_rules("TC-801")
    assert rules["status"] == "success"
    assert rules["refundable"] is True
    assert rules["checked_bags_included"] == 2


def test_hotel_search_guided_error_on_impossible_budget() -> None:
    """Overly tight hotel filters return guided recovery instructions with minimum feasible rate."""
    res = search_boutique_and_chain_hotels(
        city="Tokyo",
        check_in_date="2026-05-11",
        check_out_date="2026-05-14",
        max_nightly_rate_usd=50.0,
    )
    assert res["status"] == "error"
    assert res["error_code"] == "NO_MATCHING_HOTELS_WITH_FILTERS"
    assert "175" in res["recovery_instructions"]


def test_hotel_cancellation_policy_guided_error_on_unknown_id() -> None:
    """Unknown hotel ID returns valid alternatives rather than raising KeyError."""
    res = check_hotel_cancellation_policy("HTL-XXX-99")
    assert res["status"] == "error"
    assert res["error_code"] == "HOTEL_ID_NOT_FOUND"
    assert "HTL-TYO-01" in res["suggested_alternatives"]


def test_budget_calculator_deterministic_math_and_cap_compliance() -> None:
    """Budget calculation accurately sums flights, hotels, daily spend, and 10% buffer."""
    res = calculate_multi_city_trip_budget(
        flight_costs_usd=[780.0, 760.0],
        hotel_costs_usd=[645.0, 330.0],
        total_days=6,
        travelers=1,
        daily_food_and_transit_per_person_usd=95.0,
        target_budget_usd=3800.0,
    )
    assert res["status"] == "success"
    assert res["flights_total_usd"] == 1540.0
    assert res["hotels_total_usd"] == 975.0
    assert res["daily_expenses_total_usd"] == 570.0
    assert res["contingency_buffer_usd"] == 308.5
    assert res["grand_total_usd"] == 3393.5
    assert res["within_budget"] is True
    assert res["budget_variance_usd"] == 406.5


def test_structured_agent_output_schemas_validate_cleanly() -> None:
    """Structured ADK `output_schema` models validate expected itinerary and critic payloads."""
    verdict = ItineraryAuditVerdict(
        approved=True,
        budget_compliant=True,
        grounding_verified=True,
        logistics_feasible=True,
        pii_free=True,
        revision_instructions="Approved with no changes.",
    )
    assert verdict.approved is True

    plan = TripItineraryPlan(
        trip_title="Tokyo & Kyoto Spring Highlights",
        cities_covered=["Tokyo", "Kyoto"],
        selected_flight_ids=["TC-801", "TC-810"],
        selected_hotel_ids=["HTL-TYO-01", "HTL-KYO-02"],
        day_by_day_plan=[
            {
                "day_number": 1,
                "city": "Tokyo",
                "theme": "Arrival & Omotesando Stroll",
                "morning": "In flight from SFO.",
                "afternoon": "Arrive HND, take Tokyo Monorail to Aoyama.",
                "evening": "Vegetarian ramen near Omotesando.",
                "transit_notes": "Tokyo Monorail + Ginza Line (35 mins).",
                "estimated_daily_spend_usd": 85.0,
            }
        ],
        estimated_total_usd=3393.5,
        budget_status="within_budget",
        traveler_preferences_applied=["vegetarian", "boutique"],
        booking_next_steps="Confirm flights and hotels explicitly before payment.",
    )
    assert plan.cities_covered == ["Tokyo", "Kyoto"]
