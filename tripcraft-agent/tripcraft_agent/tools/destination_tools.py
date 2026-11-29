"""Destination vector-store retrieval and multi-city budget calculation tools."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from tripcraft_agent.memory.session_store import get_destination_vector_store
from tripcraft_agent.models.schemas import (
    BudgetBreakdownOutput,
    BudgetCalculationInput,
    DestinationGuideHit,
    DestinationSearchInput,
    DestinationSearchOutput,
    GuidedToolError,
)


def search_curated_destination_guides(
    query: str,
    city: str | None = None,
    top_k: int = 3,
) -> dict[str, Any]:
    """Semantically search the persistent destination vector store for local travel guidance.

    Retrieves transit tips, inter-city rail connections, dietary/vegetarian dining
    recommendations, and pacing advice from the persistent SQLite vector store
    (or Vertex AI Search when deployed to Google Cloud).

    Args:
        query: Natural-language travel query describing what information is needed
            (e.g., `"Shinkansen transfer from Tokyo to Kyoto and vegetarian ramen"`).
        city: Optional city filter (`"Tokyo"`, `"Kyoto"`, `"Lisbon"`, `"Porto"`,
            `"Reykjavik"`, or `"Zurich"`). Omit to search across all cities.
        top_k: Maximum number of ranked guide snippets to return (between 1 and 8).

    Returns:
        A `DestinationSearchOutput` dictionary containing ranked `DestinationGuideHit`
        entries, or a `GuidedToolError` if the query is invalid or yields no hits.
    """
    try:
        validated = DestinationSearchInput(query=query, city=city, top_k=top_k)
    except ValidationError as exc:
        return GuidedToolError(
            error_code="INVALID_DESTINATION_QUERY",
            message=f"Destination guide search arguments failed validation: {exc}",
            recovery_instructions=(
                "Provide a natural-language `query` of 3-300 characters and `top_k` between 1 and 8."
            ),
            suggested_alternatives=["Tokyo transit and dining", "Kyoto temples and shojin ryori"],
        ).model_dump()

    store = get_destination_vector_store()
    hits = store.semantic_search(
        query=validated.query,
        city=validated.city,
        top_k=validated.top_k,
    )

    if not hits:
        return GuidedToolError(
            error_code="NO_DESTINATION_GUIDES_FOUND",
            message=(
                f"No curated destination guides matched query='{validated.query}' "
                f"(city={validated.city})."
            ),
            recovery_instructions=(
                "Remove the `city` filter or broaden the query using terms like 'transit', "
                "'dining', 'culture', or 'nature'."
            ),
            suggested_alternatives=["Tokyo", "Kyoto", "Lisbon", "Porto", "Reykjavik", "Zurich"],
        ).model_dump()

    return DestinationSearchOutput(
        query=validated.query,
        results=[DestinationGuideHit(**hit) for hit in hits],
    ).model_dump()


def calculate_multi_city_trip_budget(
    flight_costs_usd: list[float],
    hotel_costs_usd: list[float],
    total_days: int,
    travelers: int = 1,
    daily_food_and_transit_per_person_usd: float = 95.0,
    target_budget_usd: float | None = None,
) -> dict[str, Any]:
    """Compute a deterministic total cost breakdown and budget compliance check.

    Sums verified flight legs, multi-city hotel stays, daily meals/transit estimates,
    and a 10% travel contingency buffer. Never rely on mental math for trip budgets;
    always call this tool to validate budget compliance before finalizing an itinerary.

    Args:
        flight_costs_usd: List of verified flight fares in USD (at least one cost required).
        hotel_costs_usd: List of verified hotel total stay costs in USD.
        total_days: Total duration of the trip in days (1 to 60).
        travelers: Number of travelers covered by the itinerary (1 to 10).
        daily_food_and_transit_per_person_usd: Estimated daily meals, local transit, and
            attraction allowance per person in USD (defaults to 95.0).
        target_budget_usd: Optional total budget ceiling in USD to check compliance against.

    Returns:
        A `BudgetBreakdownOutput` dictionary with itemized totals, `within_budget` flag,
        and `budget_variance_usd`, or a `GuidedToolError` if inputs are invalid.
    """
    try:
        validated = BudgetCalculationInput(
            flight_costs_usd=flight_costs_usd,
            hotel_costs_usd=hotel_costs_usd,
            total_days=total_days,
            travelers=travelers,
            daily_food_and_transit_per_person_usd=daily_food_and_transit_per_person_usd,
            target_budget_usd=target_budget_usd,
        )
    except ValidationError as exc:
        return GuidedToolError(
            error_code="INVALID_BUDGET_INPUTS",
            message=f"Budget calculation arguments failed validation: {exc}",
            recovery_instructions=(
                "Pass positive numeric lists for flight_costs_usd (non-empty) and hotel_costs_usd, "
                "with total_days between 1 and 60."
            ),
            suggested_alternatives=["flight_costs_usd=[780.0, 760.0]", "total_days=7"],
        ).model_dump()

    flights_total = round(sum(validated.flight_costs_usd) * validated.travelers, 2)
    hotels_total = round(sum(validated.hotel_costs_usd), 2)
    daily_total = round(
        validated.total_days
        * validated.travelers
        * validated.daily_food_and_transit_per_person_usd,
        2,
    )
    subtotal = flights_total + hotels_total + daily_total
    contingency = round(subtotal * 0.10, 2)
    grand_total = round(subtotal + contingency, 2)

    within_budget = True
    variance: float | None = None
    if validated.target_budget_usd is not None:
        variance = round(validated.target_budget_usd - grand_total, 2)
        within_budget = grand_total <= validated.target_budget_usd

    return BudgetBreakdownOutput(
        flights_total_usd=flights_total,
        hotels_total_usd=hotels_total,
        daily_expenses_total_usd=daily_total,
        contingency_buffer_usd=contingency,
        grand_total_usd=grand_total,
        within_budget=within_budget,
        budget_variance_usd=variance,
    ).model_dump()
