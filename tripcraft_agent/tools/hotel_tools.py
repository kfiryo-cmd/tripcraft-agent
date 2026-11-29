"""Hotel discovery and cancellation-policy verification tools for TripCraft."""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import ValidationError

from tripcraft_agent.models.schemas import (
    CancellationPolicyOutput,
    GuidedToolError,
    HotelOption,
    HotelSearchInput,
    HotelSearchOutput,
)
from tripcraft_agent.data.catalog import SYNTHETIC_HOTELS


def search_boutique_and_chain_hotels(
    city: str,
    check_in_date: str,
    check_out_date: str,
    max_nightly_rate_usd: float | None = None,
    preferred_style: str = "any",
    require_free_cancellation: bool = False,
) -> dict[str, Any]:
    """Search synthetic boutique, ryokan, eco, and chain hotels in a destination city.

    Validates stay dates, nightly budget cap, and style preferences against
    `HotelSearchInput`. Returns structured stay totals including required
    deposits so downstream agents can evaluate Human-in-the-Loop thresholds.

    Args:
        city: Destination city name (e.g., `"Tokyo"`, `"Kyoto"`, `"Lisbon"`, `"Porto"`,
            `"Reykjavik"`, `"Zurich"`).
        check_in_date: Check-in date in ISO-8601 format `YYYY-MM-DD`.
        check_out_date: Check-out date in ISO-8601 format `YYYY-MM-DD` (must be after check_in_date).
        max_nightly_rate_usd: Optional maximum nightly price cap in USD.
        preferred_style: Accommodation style filter: `"any"`, `"boutique"`, `"chain"`,
            `"ryokan"`, or `"eco"`.
        require_free_cancellation: If True, return only properties with free cancellation.

    Returns:
        A `HotelSearchOutput` dictionary with matching hotel options and computed
        multi-night totals, or a `GuidedToolError` with explicit recovery hints.
    """
    try:
        validated = HotelSearchInput(
            city=city.strip(),
            check_in_date=check_in_date,
            check_out_date=check_out_date,
            max_nightly_rate_usd=max_nightly_rate_usd,
            preferred_style=preferred_style.strip().lower(),  # type: ignore[arg-type]
            require_free_cancellation=require_free_cancellation,
        )
    except ValidationError as exc:
        return GuidedToolError(
            error_code="INVALID_HOTEL_SEARCH_PARAMETERS",
            message=f"Hotel search parameters failed validation: {exc}",
            recovery_instructions=(
                "Confirm check_out_date is strictly later than check_in_date (YYYY-MM-DD), "
                "stay length is 1-30 nights, and preferred_style is one of any/boutique/chain/ryokan/eco."
            ),
            suggested_alternatives=["any", "boutique", "chain", "ryokan", "eco"],
        ).model_dump()

    supported_cities = sorted({h["city"] for h in SYNTHETIC_HOTELS})
    city_matches = [
        h for h in SYNTHETIC_HOTELS if h["city"].lower() == validated.city.lower()
    ]
    if not city_matches:
        return GuidedToolError(
            error_code="UNSUPPORTED_HOTEL_CITY",
            message=f"No synthetic hotel inventory exists for city '{validated.city}'.",
            recovery_instructions=(
                "Select one of the supported destination cities listed in "
                "`suggested_alternatives` and inform the traveler clearly."
            ),
            suggested_alternatives=supported_cities,
        ).model_dump()

    nights = (
        date.fromisoformat(validated.check_out_date)
        - date.fromisoformat(validated.check_in_date)
    ).days

    filtered: list[HotelOption] = []
    for raw in city_matches:
        if validated.preferred_style != "any" and raw["style"] != validated.preferred_style:
            continue
        if (
            validated.max_nightly_rate_usd is not None
            and raw["nightly_rate_usd"] > validated.max_nightly_rate_usd
        ):
            continue
        if validated.require_free_cancellation and not raw["free_cancellation"]:
            continue
        filtered.append(
            HotelOption(
                hotel_id=raw["hotel_id"],
                name=raw["name"],
                city=raw["city"],
                neighborhood=raw["neighborhood"],
                style=raw["style"],
                rating=raw["rating"],
                nightly_rate_usd=raw["nightly_rate_usd"],
                total_stay_usd=round(raw["nightly_rate_usd"] * nights, 2),
                deposit_required_usd=raw["deposit_required_usd"],
                free_cancellation=raw["free_cancellation"],
                amenities=list(raw["amenities"]),
            )
        )

    if not filtered:
        lowest_rate = min(h["nightly_rate_usd"] for h in city_matches)
        return GuidedToolError(
            error_code="NO_MATCHING_HOTELS_WITH_FILTERS",
            message=(
                f"Hotels exist in {validated.city}, but none matched style='{validated.preferred_style}', "
                f"max_nightly_rate_usd={validated.max_nightly_rate_usd}, "
                f"require_free_cancellation={validated.require_free_cancellation}."
            ),
            recovery_instructions=(
                f"Retry `search_boutique_and_chain_hotels` with `preferred_style='any'` or "
                f"raise `max_nightly_rate_usd` to at least ${lowest_rate:.0f}/night."
            ),
            suggested_alternatives=[
                f"max_nightly_rate_usd={int(lowest_rate)}",
                "preferred_style='any'",
                "require_free_cancellation=False",
            ],
        ).model_dump()

    filtered.sort(key=lambda item: (-item.rating, item.nightly_rate_usd))
    return HotelSearchOutput(
        city=city_matches[0]["city"],
        nights=nights,
        hotels=filtered,
    ).model_dump()


def check_hotel_cancellation_policy(hotel_id: str) -> dict[str, Any]:
    """Check refundability, deposit amount, and cancellation deadline for a hotel ID.

    Always invoke this tool before requesting a hotel deposit so the traveler is
    informed whether the deposit is non-refundable or subject to penalties.

    Args:
        hotel_id: Verified synthetic hotel identifier (e.g., `"HTL-TYO-01"`).

    Returns:
        A `CancellationPolicyOutput` dictionary with deposit and deadline rules,
        or a `GuidedToolError` listing valid hotel IDs if not found.
    """
    cleaned_id = hotel_id.strip().upper()
    for raw in SYNTHETIC_HOTELS:
        if raw["hotel_id"] == cleaned_id:
            return CancellationPolicyOutput(
                hotel_id=raw["hotel_id"],
                hotel_name=raw["name"],
                free_cancellation=raw["free_cancellation"],
                free_cancellation_deadline_hours=raw["free_cancellation_deadline_hours"],
                deposit_required_usd=raw["deposit_required_usd"],
                non_refundable_penalty_pct=raw["non_refundable_penalty_pct"],
            ).model_dump()

    valid_ids = [h["hotel_id"] for h in SYNTHETIC_HOTELS]
    return GuidedToolError(
        error_code="HOTEL_ID_NOT_FOUND",
        message=f"Hotel ID '{hotel_id}' was not found in the verified property catalog.",
        recovery_instructions=(
            "Call `search_boutique_and_chain_hotels` to get a verified hotel_id (format HTL-XXX-##) "
            "before calling `check_hotel_cancellation_policy`."
        ),
        suggested_alternatives=valid_ids,
    ).model_dump()
