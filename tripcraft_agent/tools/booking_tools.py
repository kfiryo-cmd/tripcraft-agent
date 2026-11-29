"""High-stakes booking and long-term preference tools with Human-in-the-Loop (HITL) hooks.

All monetary reservations and destructive cancellations are wrapped with ADK
`FunctionTool(..., require_confirmation=...)` so execution pauses and demands
explicit human confirmation before mutating synthetic reservation state.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from google.adk.tools import FunctionTool, ToolContext
from pydantic import ValidationError

from tripcraft_agent.config import settings
from tripcraft_agent.memory.async_memory import get_memory_consolidator
from tripcraft_agent.models.schemas import (
    BookingReceipt,
    CancelReservationInput,
    FlightReservationInput,
    GuidedToolError,
    HotelDepositInput,
    TravelerPreferenceInput,
)
from tripcraft_agent.observability.pii_redactor import get_pii_redactor
from tripcraft_agent.data.catalog import SYNTHETIC_FLIGHTS, SYNTHETIC_HOTELS


class SyntheticBookingLedger:
    """Persistent SQLite ledger recording synthetic flight/hotel reservations."""

    def __init__(self, db_path: str | None = None) -> None:
        self._db_path = db_path or settings.memory_db_path
        Path(self._db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS synthetic_reservations (
                    confirmation_code TEXT PRIMARY KEY,
                    item_type TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    traveler_alias TEXT NOT NULL,
                    amount_usd REAL NOT NULL,
                    status TEXT NOT NULL,
                    human_confirmed INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def record_booking(
        self,
        *,
        confirmation_code: str,
        item_type: str,
        item_id: str,
        traveler_alias: str,
        amount_usd: float,
        human_confirmed: bool,
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO synthetic_reservations
                (confirmation_code, item_type, item_id, traveler_alias, amount_usd, status, human_confirmed, created_at)
                VALUES (?, ?, ?, ?, ?, 'confirmed', ?, ?)
                """,
                (
                    confirmation_code,
                    item_type,
                    item_id,
                    traveler_alias,
                    amount_usd,
                    1 if human_confirmed else 0,
                    now,
                ),
            )

    def get_booking(self, confirmation_code: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM synthetic_reservations WHERE confirmation_code = ?",
                (confirmation_code,),
            ).fetchone()
        return dict(row) if row is not None else None

    def mark_cancelled(self, confirmation_code: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE synthetic_reservations SET status = 'cancelled' WHERE confirmation_code = ? AND status = 'confirmed'",
                (confirmation_code,),
            )
            return cursor.rowcount > 0


def _make_confirmation_code(prefix: str, seed: str) -> str:
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:6].upper()
    return f"TRIP-{prefix}{digest}"[:14]


def requires_hotel_deposit_confirmation(
    hotel_id: str,
    check_in_date: str,
    check_out_date: str,
    traveler_alias: str,
    deposit_amount_usd: float,
    is_non_refundable: bool,
    tool_context: ToolContext | None = None,
) -> bool:
    """Conditional ADK HITL predicate for `charge_hotel_booking_deposit`.

    Pauses execution for explicit human approval whenever:
    - The deposit meets or exceeds `settings.hitl_hotel_deposit_threshold_usd` ($200 default), OR
    - The deposit is non-refundable under hotel cancellation rules.
    """
    del hotel_id, check_in_date, check_out_date, traveler_alias, tool_context
    return is_non_refundable or deposit_amount_usd >= settings.hitl_hotel_deposit_threshold_usd


def reserve_flight_itinerary(
    flight_id: str,
    departure_date: str,
    traveler_alias: str,
    seat_preference: str = "no_preference",
    quoted_price_usd: float = 0.0,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Commit a synthetic flight reservation (ALWAYS requires human confirmation).

    High-stakes financial action protected by ADK `FunctionTool(require_confirmation=True)`.
    Validates that the flight ID exists in the catalog, scrubs any accidentally passed
    PII from `traveler_alias`, and records a confirmed synthetic receipt in SQLite.

    Args:
        flight_id: Verified synthetic flight identifier (format `TC-###`, e.g., `"TC-801"`).
        departure_date: Departure date in ISO-8601 format `YYYY-MM-DD`.
        traveler_alias: Display name or booking alias for the passenger (no passport/card numbers).
        seat_preference: Cabin seat preference (`"window"`, `"aisle"`, or `"no_preference"`).
        quoted_price_usd: Quoted USD fare previously reviewed by the traveler.
        tool_context: ADK runtime `ToolContext` carrying `tool_confirmation` approval metadata.

    Returns:
        A `BookingReceipt` dictionary with confirmation code and approval audit flag,
        or a `GuidedToolError` with recovery steps if validation fails.
    """
    redactor = get_pii_redactor()
    safe_alias = redactor.redact_text(traveler_alias)

    try:
        validated = FlightReservationInput(
            flight_id=flight_id.strip().upper(),
            departure_date=departure_date,
            traveler_alias=safe_alias,
            seat_preference=seat_preference.strip().lower(),  # type: ignore[arg-type]
            quoted_price_usd=quoted_price_usd,
        )
    except ValidationError as exc:
        return GuidedToolError(
            error_code="INVALID_FLIGHT_RESERVATION_INPUT",
            message=f"Flight reservation arguments failed validation: {exc}",
            recovery_instructions=(
                "Verify flight_id matches TC-###, departure_date is YYYY-MM-DD, "
                "seat_preference is window/aisle/no_preference, and quoted_price_usd > 0."
            ),
            suggested_alternatives=["TC-801", "TC-810", "TC-204"],
        ).model_dump()

    flight_match = next(
        (f for f in SYNTHETIC_FLIGHTS if f["flight_id"] == validated.flight_id), None
    )
    if flight_match is None:
        return GuidedToolError(
            error_code="UNVERIFIED_FLIGHT_ID",
            message=f"Cannot reserve unknown flight '{validated.flight_id}'.",
            recovery_instructions=(
                "Call `search_direct_and_connecting_flights` first and present verified "
                "options to the traveler before retrying `reserve_flight_itinerary`."
            ),
            suggested_alternatives=[f["flight_id"] for f in SYNTHETIC_FLIGHTS],
        ).model_dump()

    human_confirmed = True
    if tool_context is not None and getattr(tool_context, "tool_confirmation", None) is not None:
        human_confirmed = bool(tool_context.tool_confirmation.confirmed)
        if not human_confirmed:
            return GuidedToolError(
                error_code="BOOKING_REJECTED_BY_TRAVELER",
                message="The traveler declined confirmation for this flight reservation.",
                recovery_instructions=(
                    "Do not retry booking automatically. Ask the traveler whether they want "
                    "a different flight, date, or cabin class."
                ),
            ).model_dump()

    code = _make_confirmation_code(
        "F", f"{validated.flight_id}:{validated.departure_date}:{validated.traveler_alias}"
    )
    ledger = SyntheticBookingLedger()
    ledger.record_booking(
        confirmation_code=code,
        item_type="flight",
        item_id=validated.flight_id,
        traveler_alias=validated.traveler_alias,
        amount_usd=validated.quoted_price_usd,
        human_confirmed=human_confirmed,
    )

    return BookingReceipt(
        status="confirmed",
        confirmation_code=code,
        item_type="flight",
        item_id=validated.flight_id,
        amount_charged_usd=validated.quoted_price_usd,
        human_confirmed=human_confirmed,
        summary=(
            f"Reserved {flight_match['airline']} {validated.flight_id} "
            f"({flight_match['origin_iata']}->{flight_match['destination_iata']}) on "
            f"{validated.departure_date} for {validated.traveler_alias} "
            f"(seat: {validated.seat_preference})."
        ),
    ).model_dump()


def charge_hotel_booking_deposit(
    hotel_id: str,
    check_in_date: str,
    check_out_date: str,
    traveler_alias: str,
    deposit_amount_usd: float,
    is_non_refundable: bool,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Authorize a synthetic hotel deposit (conditionally gated by HITL confirmation).

    Protected by ADK `FunctionTool(require_confirmation=requires_hotel_deposit_confirmation)`:
    automatically pauses for explicit human confirmation whenever the deposit is
    non-refundable OR meets/exceeds the configured USD threshold ($200 default).

    Args:
        hotel_id: Verified synthetic hotel identifier (format `HTL-XXX-##`, e.g., `"HTL-TYO-01"`).
        check_in_date: Check-in date in ISO-8601 format `YYYY-MM-DD`.
        check_out_date: Check-out date in ISO-8601 format `YYYY-MM-DD`.
        traveler_alias: Display name or booking alias for the guest (no sensitive PII).
        deposit_amount_usd: Deposit amount in USD matching hotel policy.
        is_non_refundable: Whether the deposit is non-refundable under hotel policy.
        tool_context: ADK runtime `ToolContext` carrying `tool_confirmation` metadata.

    Returns:
        A `BookingReceipt` dictionary confirming the synthetic deposit hold,
        or a `GuidedToolError` with recovery instructions if invalid or declined.
    """
    redactor = get_pii_redactor()
    safe_alias = redactor.redact_text(traveler_alias)

    try:
        validated = HotelDepositInput(
            hotel_id=hotel_id.strip().upper(),
            check_in_date=check_in_date,
            check_out_date=check_out_date,
            traveler_alias=safe_alias,
            deposit_amount_usd=deposit_amount_usd,
            is_non_refundable=is_non_refundable,
        )
    except ValidationError as exc:
        return GuidedToolError(
            error_code="INVALID_HOTEL_DEPOSIT_INPUT",
            message=f"Hotel deposit arguments failed validation: {exc}",
            recovery_instructions=(
                "Verify hotel_id matches HTL-XXX-##, check_out_date > check_in_date, "
                "and deposit_amount_usd is positive and <= $10,000."
            ),
            suggested_alternatives=[h["hotel_id"] for h in SYNTHETIC_HOTELS],
        ).model_dump()

    hotel_match = next(
        (h for h in SYNTHETIC_HOTELS if h["hotel_id"] == validated.hotel_id), None
    )
    if hotel_match is None:
        return GuidedToolError(
            error_code="UNVERIFIED_HOTEL_ID",
            message=f"Hotel ID '{validated.hotel_id}' does not exist in the verified catalog.",
            recovery_instructions=(
                "Call `search_boutique_and_chain_hotels` and `check_hotel_cancellation_policy` "
                "before attempting `charge_hotel_booking_deposit`."
            ),
            suggested_alternatives=[h["hotel_id"] for h in SYNTHETIC_HOTELS],
        ).model_dump()

    human_confirmed = not requires_hotel_deposit_confirmation(
        hotel_id=validated.hotel_id,
        check_in_date=validated.check_in_date,
        check_out_date=validated.check_out_date,
        traveler_alias=validated.traveler_alias,
        deposit_amount_usd=validated.deposit_amount_usd,
        is_non_refundable=validated.is_non_refundable,
        tool_context=tool_context,
    )
    if tool_context is not None and getattr(tool_context, "tool_confirmation", None) is not None:
        human_confirmed = bool(tool_context.tool_confirmation.confirmed)
        if not human_confirmed:
            return GuidedToolError(
                error_code="DEPOSIT_REJECTED_BY_TRAVELER",
                message="The traveler declined confirmation for the hotel booking deposit.",
                recovery_instructions=(
                    "Offer a refundable hotel or lower-deposit alternative from "
                    "`search_boutique_and_chain_hotels(require_free_cancellation=True)`."
                ),
            ).model_dump()

    code = _make_confirmation_code(
        "H", f"{validated.hotel_id}:{validated.check_in_date}:{validated.traveler_alias}"
    )
    ledger = SyntheticBookingLedger()
    ledger.record_booking(
        confirmation_code=code,
        item_type="hotel",
        item_id=validated.hotel_id,
        traveler_alias=validated.traveler_alias,
        amount_usd=validated.deposit_amount_usd,
        human_confirmed=human_confirmed,
    )

    return BookingReceipt(
        status="confirmed",
        confirmation_code=code,
        item_type="hotel",
        item_id=validated.hotel_id,
        amount_charged_usd=validated.deposit_amount_usd,
        human_confirmed=human_confirmed,
        summary=(
            f"Authorized ${validated.deposit_amount_usd:.2f} synthetic deposit at "
            f"{hotel_match['name']} ({hotel_match['city']}) for "
            f"{validated.check_in_date} to {validated.check_out_date}."
        ),
    ).model_dump()


def cancel_confirmed_reservation(
    confirmation_code: str,
    cancellation_reason: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Cancel an existing synthetic flight or hotel booking (ALWAYS requires confirmation).

    Protected by ADK `FunctionTool(require_confirmation=True)` to prevent accidental
    destructive cancellation of confirmed reservations.

    Args:
        confirmation_code: Existing synthetic confirmation code (format `TRIP-XXXXXXX`).
        cancellation_reason: Traveler-provided reason for cancelling the reservation.
        tool_context: ADK runtime `ToolContext` carrying confirmation metadata.

    Returns:
        A `BookingReceipt` with `status="cancelled"`, or a `GuidedToolError` if the
        confirmation code is unknown or already cancelled.
    """
    try:
        validated = CancelReservationInput(
            confirmation_code=confirmation_code.strip().upper(),
            cancellation_reason=cancellation_reason.strip(),
        )
    except ValidationError as exc:
        return GuidedToolError(
            error_code="INVALID_CANCELLATION_INPUT",
            message=f"Cancellation arguments failed validation: {exc}",
            recovery_instructions=(
                "Ask the traveler to confirm the exact confirmation code (format TRIP-XXXXXXX) "
                "and a brief reason before retrying `cancel_confirmed_reservation`."
            ),
        ).model_dump()

    if (
        tool_context is not None
        and getattr(tool_context, "tool_confirmation", None) is not None
        and not tool_context.tool_confirmation.confirmed
    ):
        return GuidedToolError(
            error_code="CANCELLATION_ABORTED_BY_TRAVELER",
            message="Traveler chose to keep the existing reservation active.",
            recovery_instructions="Confirm to the traveler that no changes were made.",
        ).model_dump()

    ledger = SyntheticBookingLedger()
    existing = ledger.get_booking(validated.confirmation_code)
    if existing is None:
        return GuidedToolError(
            error_code="RESERVATION_NOT_FOUND",
            message=f"No synthetic reservation found with code '{validated.confirmation_code}'.",
            recovery_instructions=(
                "Ask the traveler to double-check their confirmation code; it starts with 'TRIP-'."
            ),
        ).model_dump()

    if not ledger.mark_cancelled(validated.confirmation_code):
        return GuidedToolError(
            error_code="RESERVATION_ALREADY_CANCELLED",
            message=f"Reservation '{validated.confirmation_code}' is already cancelled.",
            recovery_instructions="Inform the traveler the booking was previously cancelled.",
        ).model_dump()

    return BookingReceipt(
        status="cancelled",
        confirmation_code=validated.confirmation_code,
        item_type="cancellation",
        item_id=str(existing["item_id"]),
        amount_charged_usd=0.0,
        human_confirmed=True,
        summary=(
            f"Cancelled reservation {validated.confirmation_code} "
            f"(item {existing['item_id']}). Reason: {validated.cancellation_reason}."
        ),
    ).model_dump()


def save_traveler_preference_memory(
    preference_category: str,
    preference_value: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Queue a non-sensitive traveler preference for async background memory storage.

    Automatically scrubs PII before enqueueing a background task so preference
    consolidation never blocks the conversation turn.

    Args:
        preference_category: Category of preference (`"seat"`, `"dietary"`,
            `"hotel_style"`, `"budget"`, `"pacing"`, or `"accessibility"`).
        preference_value: Concise non-sensitive preference statement
            (e.g., `"Prefers aisle seats and vegetarian dining"`).
        tool_context: Optional ADK `ToolContext` providing the active `user_id`.

    Returns:
        A confirmation dictionary showing the scrubbed preference queued for async
        persistence, or a `GuidedToolError` if validation fails.
    """
    try:
        validated = TravelerPreferenceInput(
            preference_category=preference_category.strip().lower(),  # type: ignore[arg-type]
            preference_value=preference_value.strip(),
        )
    except ValidationError as exc:
        return GuidedToolError(
            error_code="INVALID_PREFERENCE_INPUT",
            message=f"Traveler preference failed validation: {exc}",
            recovery_instructions=(
                "Choose a valid preference_category (seat, dietary, hotel_style, budget, "
                "pacing, accessibility) and a concise non-PII description."
            ),
            suggested_alternatives=[
                "seat",
                "dietary",
                "hotel_style",
                "budget",
                "pacing",
                "accessibility",
            ],
        ).model_dump()

    user_id = "default_traveler"
    if tool_context is not None and getattr(tool_context, "_invocation_context", None):
        session = getattr(tool_context._invocation_context, "session", None)
        if session is not None and getattr(session, "user_id", None):
            user_id = str(session.user_id)

    consolidator = get_memory_consolidator()
    scrubbed_value = consolidator.schedule_preference_save(
        user_id=user_id,
        category=validated.preference_category,
        preference_text=validated.preference_value,
    )
    return {
        "status": "queued_async",
        "user_id": user_id,
        "preference_category": validated.preference_category,
        "stored_preference": scrubbed_value,
    }


def approve_itinerary_and_exit_loop(
    approval_summary: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Signal that the self-eval critic approved the draft itinerary and exit the LoopAgent.

    Sets `tool_context.actions.escalate = True` per ADK `LoopAgent` termination
    conventions so refinement stops immediately once all quality gates pass.

    Args:
        approval_summary: Short summary explaining why the itinerary passed all checks.
        tool_context: ADK `ToolContext` whose `actions.escalate` flag terminates the loop.

    Returns:
        A structured acknowledgment dictionary confirming loop exit.
    """
    tool_context.actions.escalate = True
    return {
        "status": "approved_and_exited",
        "approval_summary": approval_summary,
    }


# ---------------------------------------------------------------------------
# HITL-Guarded ADK FunctionTool Wrappers
# ---------------------------------------------------------------------------

reserve_flight_itinerary_tool = FunctionTool(
    func=reserve_flight_itinerary,
    require_confirmation=True,
)

charge_hotel_booking_deposit_tool = FunctionTool(
    func=charge_hotel_booking_deposit,
    require_confirmation=requires_hotel_deposit_confirmation,
)

cancel_confirmed_reservation_tool = FunctionTool(
    func=cancel_confirmed_reservation,
    require_confirmation=True,
)
