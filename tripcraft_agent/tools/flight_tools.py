"""Flight research and fare-rule verification tools for TripCraft.

All tools enforce strict Pydantic v2 input/output schemas and return
`GuidedToolError` payloads with concrete recovery steps rather than raising
unhandled exceptions when LLM inputs are invalid or unavailable.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from tripcraft_agent.data.catalog import (
    CITY_TO_AIRPORTS,
    SUPPORTED_AIRPORTS,
    SYNTHETIC_FLIGHTS,
)
from tripcraft_agent.models.schemas import (
    CabinClass,
    FlightFareRulesOutput,
    FlightOption,
    FlightSearchInput,
    FlightSearchOutput,
    GuidedToolError,
)


def _suggest_iata_for_text(raw_value: str) -> list[str]:
    """Return suggested 3-letter IATA airport codes for a raw city or invalid code."""
    normalized = raw_value.strip().lower()
    if normalized in CITY_TO_AIRPORTS:
        return CITY_TO_AIRPORTS[normalized]
    matches = [
        code
        for code, city_name in SUPPORTED_AIRPORTS.items()
        if normalized and (normalized in city_name.lower() or normalized in code.lower())
    ]
    return matches or sorted(SUPPORTED_AIRPORTS.keys())


def search_direct_and_connecting_flights(
    origin_iata: str,
    destination_iata: str,
    departure_date: str,
    cabin_class: str = "economy",
    max_price_usd: float | None = None,
    direct_only: bool = False,
) -> dict[str, Any]:
    """Search synthetic direct and connecting flights between two IATA airports.

    Validates airport codes, departure date, and optional budget/stop filters
    against `FlightSearchInput`. If an invalid airport code or empty result set
    occurs, returns a structured `GuidedToolError` with explicit recovery steps
    instead of throwing an exception.

    Args:
        origin_iata: 3-letter uppercase IATA departure airport code (e.g., "SFO", "JFK", "LHR").
        destination_iata: 3-letter uppercase IATA arrival airport code (e.g., "HND", "NRT", "LIS", "KEF").
        departure_date: Outbound travel date in strict ISO-8601 format `YYYY-MM-DD`.
        cabin_class: Desired cabin class: `"economy"`, `"premium_economy"`, or `"business"`.
        max_price_usd: Optional maximum one-way per-passenger fare in USD.
        direct_only: If True, exclude connecting itineraries and return nonstop flights only.

    Returns:
        A `FlightSearchOutput` dictionary (`status="success"`, `flights=[...]`) on success,
        or a `GuidedToolError` dictionary (`status="error"`, `recovery_instructions=...`)
        explaining exactly how to fix the query.
    """
    cleaned_origin = origin_iata.strip().upper()
    cleaned_dest = destination_iata.strip().upper()

    if cleaned_origin not in SUPPORTED_AIRPORTS:
        suggestions = _suggest_iata_for_text(origin_iata)
        return GuidedToolError(
            error_code="INVALID_ORIGIN_IATA",
            message=f"'{origin_iata}' is not a supported 3-letter IATA origin airport code.",
            recovery_instructions=(
                "Convert the departure city into one of the supported 3-letter IATA codes "
                "listed in `suggested_alternatives` and retry `search_direct_and_connecting_flights`."
            ),
            suggested_alternatives=suggestions,
        ).model_dump()

    if cleaned_dest not in SUPPORTED_AIRPORTS:
        suggestions = _suggest_iata_for_text(destination_iata)
        return GuidedToolError(
            error_code="INVALID_DESTINATION_IATA",
            message=f"'{destination_iata}' is not a supported 3-letter IATA destination airport code.",
            recovery_instructions=(
                "Convert the destination city into a supported 3-letter IATA airport code "
                "(for example, 'HND' or 'NRT' for Tokyo, 'KIX' for Kyoto/Osaka) and retry."
            ),
            suggested_alternatives=suggestions,
        ).model_dump()

    try:
        validated = FlightSearchInput(
            origin_iata=cleaned_origin,
            destination_iata=cleaned_dest,
            departure_date=departure_date,
            cabin_class=CabinClass(cabin_class.strip().lower()),
            max_price_usd=max_price_usd,
            direct_only=direct_only,
        )
    except (ValidationError, ValueError) as exc:
        return GuidedToolError(
            error_code="INVALID_FLIGHT_SEARCH_PARAMETERS",
            message=f"Flight search parameters failed schema validation: {exc}",
            recovery_instructions=(
                "Ensure departure_date uses YYYY-MM-DD, origin_iata != destination_iata, "
                "cabin_class is one of economy/premium_economy/business, and max_price_usd > 0."
            ),
            suggested_alternatives=["economy", "premium_economy", "business"],
        ).model_dump()

    matches: list[FlightOption] = []
    for raw in SYNTHETIC_FLIGHTS:
        if (
            raw["origin_iata"] != validated.origin_iata
            or raw["destination_iata"] != validated.destination_iata
        ):
            continue
        if validated.direct_only and raw["stops"] > 0:
            continue
        quoted_fare = float(raw["fares"][validated.cabin_class.value])
        if validated.max_price_usd is not None and quoted_fare > validated.max_price_usd:
            continue
        matches.append(
            FlightOption(
                flight_id=raw["flight_id"],
                airline=raw["airline"],
                origin_iata=raw["origin_iata"],
                destination_iata=raw["destination_iata"],
                departure_local_time=raw["departure_local_time"],
                arrival_local_time=raw["arrival_local_time"],
                duration_hours=raw["duration_hours"],
                stops=raw["stops"],
                cabin_class=validated.cabin_class,
                price_usd=quoted_fare,
                seats_remaining=raw["seats_remaining"],
                refundable=raw["refundable"],
            )
        )

    if not matches:
        available_routes = sorted(
            {f"{f['origin_iata']}->{f['destination_iata']}" for f in SYNTHETIC_FLIGHTS}
        )
        return GuidedToolError(
            error_code="NO_MATCHING_FLIGHTS",
            message=(
                f"No flights matched {validated.origin_iata}->{validated.destination_iata} "
                f"in {validated.cabin_class.value} (max_price_usd={validated.max_price_usd}, "
                f"direct_only={validated.direct_only})."
            ),
            recovery_instructions=(
                "Relax `max_price_usd`, set `direct_only=False`, try `cabin_class='economy'`, "
                "or check an alternate nearby hub airport from `suggested_alternatives`."
            ),
            suggested_alternatives=available_routes,
        ).model_dump()

    matches.sort(key=lambda item: item.price_usd)
    return FlightSearchOutput(
        origin_iata=validated.origin_iata,
        destination_iata=validated.destination_iata,
        departure_date=validated.departure_date,
        flights=matches,
    ).model_dump()


def verify_flight_fare_rules(flight_id: str) -> dict[str, Any]:
    """Retrieve baggage allowance, refundability, and change-fee rules for a flight ID.

    Always call this tool before recommending or booking a flight when the traveler
    asks about baggage, flexible changes, or refundability.

    Args:
        flight_id: Verified synthetic flight identifier returned by
            `search_direct_and_connecting_flights` (e.g., `"TC-801"`).

    Returns:
        A `FlightFareRulesOutput` dictionary with baggage and refund terms, or a
        `GuidedToolError` listing valid catalog flight IDs if not found.
    """
    cleaned_id = flight_id.strip().upper()
    for raw in SYNTHETIC_FLIGHTS:
        if raw["flight_id"] == cleaned_id:
            return FlightFareRulesOutput(
                flight_id=raw["flight_id"],
                airline=raw["airline"],
                carry_on_included=raw["carry_on_included"],
                checked_bags_included=raw["checked_bags_included"],
                change_fee_usd=raw["change_fee_usd"],
                refundable=raw["refundable"],
                seat_selection_included=raw["seat_selection_included"],
                notes=raw["notes"],
            ).model_dump()

    valid_ids = [f["flight_id"] for f in SYNTHETIC_FLIGHTS]
    return GuidedToolError(
        error_code="FLIGHT_ID_NOT_FOUND",
        message=f"Flight ID '{flight_id}' does not exist in the verified flight catalog.",
        recovery_instructions=(
            "Call `search_direct_and_connecting_flights` first to obtain a valid flight_id "
            "matching format TC-###, then retry `verify_flight_fare_rules`."
        ),
        suggested_alternatives=valid_ids,
    ).model_dump()
