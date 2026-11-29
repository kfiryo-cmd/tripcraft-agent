"""Strict Pydantic v2 input and output JSON schemas for TripCraft.

Every tool validates incoming LLM arguments against a strict input schema
(`extra="forbid"`) and emits a validated structured output or a `GuidedToolError`
containing explicit recovery instructions for the LLM. Structured agent outputs
(`TripItineraryPlan`, `ItineraryAuditVerdict`) constrain downstream generation
via ADK `output_schema`.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CabinClass(StrEnum):
    """Supported airline cabin classes."""

    ECONOMY = "economy"
    PREMIUM_ECONOMY = "premium_economy"
    BUSINESS = "business"


class GuidedToolError(BaseModel):
    """Structured tool error providing explicit recovery guidance to the LLM."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["error"] = "error"
    error_code: str = Field(
        description="Machine-readable error identifier (e.g., INVALID_IATA_CODE)."
    )
    message: str = Field(description="Clear human-readable explanation of what failed.")
    recovery_instructions: str = Field(
        description="Actionable step-by-step instructions the agent should follow to recover."
    )
    suggested_alternatives: list[str] = Field(
        default_factory=list,
        description="Concrete valid inputs or alternative actions the agent can try next.",
    )


# ---------------------------------------------------------------------------
# Flight Tool Schemas
# ---------------------------------------------------------------------------


class FlightSearchInput(BaseModel):
    """Strict input contract for `search_direct_and_connecting_flights`."""

    model_config = ConfigDict(extra="forbid")

    origin_iata: str = Field(
        min_length=3,
        max_length=3,
        pattern=r"^[A-Z]{3}$",
        description="3-letter uppercase IATA departure airport code (e.g., SFO, JFK, LHR).",
    )
    destination_iata: str = Field(
        min_length=3,
        max_length=3,
        pattern=r"^[A-Z]{3}$",
        description="3-letter uppercase IATA arrival airport code (e.g., HND, LIS, KEF).",
    )
    departure_date: str = Field(
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Outbound departure date in ISO-8601 format YYYY-MM-DD.",
    )
    cabin_class: CabinClass = Field(
        default=CabinClass.ECONOMY,
        description="Requested cabin class: economy, premium_economy, or business.",
    )
    max_price_usd: float | None = Field(
        default=None,
        gt=0,
        le=25000,
        description="Optional maximum one-way per-passenger fare in USD.",
    )
    direct_only: bool = Field(
        default=False,
        description="If true, return only nonstop flights with zero layovers.",
    )

    @model_validator(mode="after")
    def validate_route_and_date(self) -> FlightSearchInput:
        if self.origin_iata == self.destination_iata:
            raise ValueError("origin_iata and destination_iata must be different airports.")
        date.fromisoformat(self.departure_date)
        return self


class FlightOption(BaseModel):
    """A single synthetic flight inventory option."""

    model_config = ConfigDict(extra="forbid")

    flight_id: str = Field(description="Unique synthetic flight identifier (e.g., TC-801).")
    airline: str = Field(description="Synthetic operating carrier name.")
    origin_iata: str = Field(description="Departure IATA code.")
    destination_iata: str = Field(description="Arrival IATA code.")
    departure_local_time: str = Field(description="Scheduled departure time (HH:MM local).")
    arrival_local_time: str = Field(description="Scheduled arrival time (HH:MM local).")
    duration_hours: float = Field(gt=0, description="Total flight duration in hours.")
    stops: int = Field(ge=0, description="Number of intermediate stops (0 for direct).")
    cabin_class: CabinClass = Field(description="Cabin class for the quoted fare.")
    price_usd: float = Field(gt=0, description="Quoted one-way price per traveler in USD.")
    seats_remaining: int = Field(ge=0, description="Remaining seats in this fare bucket.")
    refundable: bool = Field(description="Whether the fare permits penalty-free refunds.")


class FlightSearchOutput(BaseModel):
    """Structured response from `search_direct_and_connecting_flights`."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    origin_iata: str
    destination_iata: str
    departure_date: str
    flights: list[FlightOption] = Field(description="Matching synthetic flight options.")


class FlightFareRulesOutput(BaseModel):
    """Structured fare and baggage rules for a specific flight ID."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    flight_id: str
    airline: str
    carry_on_included: bool
    checked_bags_included: int
    change_fee_usd: float
    refundable: bool
    seat_selection_included: bool
    notes: str


# ---------------------------------------------------------------------------
# Hotel Tool Schemas
# ---------------------------------------------------------------------------


class HotelSearchInput(BaseModel):
    """Strict input contract for `search_boutique_and_chain_hotels`."""

    model_config = ConfigDict(extra="forbid")

    city: str = Field(
        min_length=2,
        max_length=60,
        description="Destination city name (e.g., Tokyo, Kyoto, Lisbon, Porto, Reykjavik, Zurich).",
    )
    check_in_date: str = Field(
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Hotel check-in date in ISO-8601 format YYYY-MM-DD.",
    )
    check_out_date: str = Field(
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Hotel check-out date in ISO-8601 format YYYY-MM-DD.",
    )
    max_nightly_rate_usd: float | None = Field(
        default=None,
        gt=0,
        le=5000,
        description="Optional maximum nightly room rate in USD.",
    )
    preferred_style: Literal["any", "boutique", "chain", "ryokan", "eco"] = Field(
        default="any",
        description="Preferred accommodation style.",
    )
    require_free_cancellation: bool = Field(
        default=False,
        description="If true, return only hotels offering free cancellation.",
    )

    @model_validator(mode="after")
    def validate_dates(self) -> HotelSearchInput:
        check_in = date.fromisoformat(self.check_in_date)
        check_out = date.fromisoformat(self.check_out_date)
        if check_out <= check_in:
            raise ValueError("check_out_date must be strictly after check_in_date.")
        if (check_out - check_in).days > 30:
            raise ValueError("Single hotel stay cannot exceed 30 nights.")
        return self


class HotelOption(BaseModel):
    """A single synthetic hotel listing."""

    model_config = ConfigDict(extra="forbid")

    hotel_id: str = Field(description="Unique synthetic hotel identifier (e.g., HTL-TYO-01).")
    name: str = Field(description="Synthetic hotel property name.")
    city: str = Field(description="City where the hotel is located.")
    neighborhood: str = Field(description="District or neighborhood name.")
    style: Literal["boutique", "chain", "ryokan", "eco"]
    rating: float = Field(ge=1.0, le=5.0)
    nightly_rate_usd: float = Field(gt=0)
    total_stay_usd: float = Field(gt=0)
    deposit_required_usd: float = Field(ge=0)
    free_cancellation: bool
    amenities: list[str]


class HotelSearchOutput(BaseModel):
    """Structured response from `search_boutique_and_chain_hotels`."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    city: str
    nights: int = Field(ge=1)
    hotels: list[HotelOption]


class CancellationPolicyOutput(BaseModel):
    """Structured cancellation and deposit rules for a hotel."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    hotel_id: str
    hotel_name: str
    free_cancellation: bool
    free_cancellation_deadline_hours: int
    deposit_required_usd: float
    non_refundable_penalty_pct: int


# ---------------------------------------------------------------------------
# Destination Knowledge Base & Budget Schemas
# ---------------------------------------------------------------------------


class DestinationSearchInput(BaseModel):
    """Strict input contract for `search_curated_destination_guides`."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        min_length=3,
        max_length=300,
        description="Natural-language travel query (e.g., vegetarian food in Kyoto, transit passes).",
    )
    city: str | None = Field(
        default=None,
        description="Optional city filter (Tokyo, Kyoto, Lisbon, Porto, Reykjavik, Zurich).",
    )
    top_k: int = Field(
        default=3,
        ge=1,
        le=8,
        description="Maximum number of destination guide snippets to retrieve.",
    )


class DestinationGuideHit(BaseModel):
    """A single semantically retrieved destination knowledge snippet."""

    model_config = ConfigDict(extra="forbid")

    doc_id: str
    city: str
    category: str
    title: str
    content: str
    similarity_score: float = Field(ge=0.0, le=1.0)


class DestinationSearchOutput(BaseModel):
    """Structured response from `search_curated_destination_guides`."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    query: str
    results: list[DestinationGuideHit]


class BudgetCalculationInput(BaseModel):
    """Strict input contract for `calculate_multi_city_trip_budget`."""

    model_config = ConfigDict(extra="forbid")

    flight_costs_usd: list[float] = Field(
        min_length=1,
        description="List of flight leg costs in USD.",
    )
    hotel_costs_usd: list[float] = Field(
        default_factory=list,
        description="List of hotel total stay costs in USD.",
    )
    total_days: int = Field(ge=1, le=60, description="Total number of trip days.")
    travelers: int = Field(default=1, ge=1, le=10, description="Number of travelers.")
    daily_food_and_transit_per_person_usd: float = Field(
        default=95.0,
        ge=20.0,
        le=1000.0,
        description="Estimated daily meals, local transit, and activities per traveler in USD.",
    )
    target_budget_usd: float | None = Field(
        default=None,
        gt=0,
        description="Optional traveler total budget cap in USD for compliance checking.",
    )


class BudgetBreakdownOutput(BaseModel):
    """Structured cost breakdown and budget compliance verdict."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    flights_total_usd: float
    hotels_total_usd: float
    daily_expenses_total_usd: float
    contingency_buffer_usd: float
    grand_total_usd: float
    within_budget: bool
    budget_variance_usd: float | None = Field(
        default=None,
        description="Positive means under budget; negative means over budget.",
    )


# ---------------------------------------------------------------------------
# High-Stakes Booking & Memory Schemas
# ---------------------------------------------------------------------------


class FlightReservationInput(BaseModel):
    """Strict input contract for HITL-guarded `reserve_flight_itinerary`."""

    model_config = ConfigDict(extra="forbid")

    flight_id: str = Field(
        pattern=r"^TC-\d{3}$",
        description="Verified synthetic flight ID from search results (format TC-###).",
    )
    departure_date: str = Field(
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Departure date in YYYY-MM-DD format.",
    )
    traveler_alias: str = Field(
        min_length=2,
        max_length=80,
        description="Traveler display name or booking alias (never pass raw passport/card numbers).",
    )
    seat_preference: Literal["window", "aisle", "no_preference"] = Field(
        default="no_preference",
        description="Cabin seat preference.",
    )
    quoted_price_usd: float = Field(
        gt=0,
        le=10000,
        description="Quoted fare in USD that the traveler reviewed and approved.",
    )


class HotelDepositInput(BaseModel):
    """Strict input contract for HITL-guarded `charge_hotel_booking_deposit`."""

    model_config = ConfigDict(extra="forbid")

    hotel_id: str = Field(
        pattern=r"^HTL-[A-Z]{3}-\d{2}$",
        description="Verified synthetic hotel ID (format HTL-XXX-##).",
    )
    check_in_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    check_out_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    traveler_alias: str = Field(min_length=2, max_length=80)
    deposit_amount_usd: float = Field(gt=0, le=10000)
    is_non_refundable: bool = Field(
        description="True if the deposit is non-refundable under hotel policy."
    )

    @model_validator(mode="after")
    def validate_stay(self) -> HotelDepositInput:
        if date.fromisoformat(self.check_out_date) <= date.fromisoformat(self.check_in_date):
            raise ValueError("check_out_date must be after check_in_date.")
        return self


class CancelReservationInput(BaseModel):
    """Strict input contract for HITL-guarded `cancel_confirmed_reservation`."""

    model_config = ConfigDict(extra="forbid")

    confirmation_code: str = Field(
        pattern=r"^TRIP-[A-Z0-9]{6,10}$",
        description="Confirmed reservation code (e.g., TRIP-FLT801).",
    )
    cancellation_reason: str = Field(
        min_length=5,
        max_length=240,
        description="Brief reason for cancelling the confirmed reservation.",
    )


class BookingReceipt(BaseModel):
    """Structured synthetic booking confirmation or cancellation receipt."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["confirmed", "cancelled"]
    confirmation_code: str
    item_type: Literal["flight", "hotel", "cancellation"]
    item_id: str
    amount_charged_usd: float = Field(ge=0)
    human_confirmed: bool
    summary: str


class TravelerPreferenceInput(BaseModel):
    """Input schema for storing long-term traveler preferences (PII-scrubbed)."""

    model_config = ConfigDict(extra="forbid")

    preference_category: Literal[
        "seat", "dietary", "hotel_style", "budget", "pacing", "accessibility"
    ]
    preference_value: str = Field(
        min_length=2,
        max_length=200,
        description="Non-sensitive preference statement (e.g., 'prefers aisle seats and vegetarian food').",
    )


# ---------------------------------------------------------------------------
# Structured Agent Output Schemas (ADK output_schema)
# ---------------------------------------------------------------------------


class ItineraryDayPlan(BaseModel):
    """Structured single-day schedule inside a multi-city itinerary."""

    day_number: int = Field(ge=1)
    city: str
    theme: str = Field(description="Short title summarizing the day's focus.")
    morning: str
    afternoon: str
    evening: str
    transit_notes: str = Field(description="Inter-city or local transit guidance.")
    estimated_daily_spend_usd: float = Field(ge=0)


class TripItineraryPlan(BaseModel):
    """Strict ADK `output_schema` emitted by `itinerary_formatter_agent`."""

    trip_title: str = Field(description="Memorable title for the multi-city itinerary.")
    cities_covered: list[str] = Field(min_length=1)
    selected_flight_ids: list[str] = Field(
        description="Verified synthetic flight IDs (e.g., TC-801) grounded in search results."
    )
    selected_hotel_ids: list[str] = Field(
        description="Verified synthetic hotel IDs (e.g., HTL-TYO-01) grounded in search results."
    )
    day_by_day_plan: list[ItineraryDayPlan] = Field(min_length=1)
    estimated_total_usd: float = Field(gt=0)
    budget_status: Literal["within_budget", "over_budget_needs_adjustment", "no_cap_specified"]
    traveler_preferences_applied: list[str] = Field(default_factory=list)
    booking_next_steps: str = Field(
        description="Explicit reminder that paid bookings require human confirmation."
    )


class ItineraryAuditVerdict(BaseModel):
    """Strict ADK `output_schema` emitted by `itinerary_self_eval_critic`."""

    approved: bool = Field(
        description="True only if all budget, grounding, logistics, and safety checks pass."
    )
    budget_compliant: bool = Field(
        description="True if total cost respects the traveler's stated budget cap."
    )
    grounding_verified: bool = Field(
        description="True if all flight/hotel IDs exist in the research outputs with no fabrications."
    )
    logistics_feasible: bool = Field(
        description="True if transfer times and multi-city sequencing are physically realistic."
    )
    pii_free: bool = Field(
        description="True if the draft contains zero raw passport numbers, cards, SSNs, or emails."
    )
    revision_instructions: str = Field(
        description="Concrete fixes required if approved is False, or 'Approved with no changes.'."
    )
