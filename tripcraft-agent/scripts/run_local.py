"""Interactive CLI runner demonstrating TripCraft end-to-end with persistent sessions and HITL.

Usage:
    python3 scripts/run_local.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from google.adk.runners import Runner
from google.genai import types

from tripcraft_agent.agent import app
from tripcraft_agent.memory.async_memory import get_memory_consolidator
from tripcraft_agent.memory.session_store import (
    create_memory_service,
    create_session_service,
)
from tripcraft_agent.observability.logging_config import get_logger
from tripcraft_agent.observability.tracing import start_span

logger = get_logger("tripcraft.cli")


async def run_interactive_cli() -> None:
    """Start an interactive multi-turn CLI session backed by persistent SQLite storage."""
    session_service = create_session_service()
    memory_service = create_memory_service()
    runner = Runner(
        app=app,
        session_service=session_service,
        memory_service=memory_service,
    )

    user_id = "demo_traveler"
    session = await session_service.create_session(
        app_name=app.name,
        user_id=user_id,
    )
    logger.info(
        "cli_session_started",
        app_name=app.name,
        user_id=user_id,
        session_id=session.id,
    )
    sys.stdout.write(
        "TripCraft Multi-City Travel Concierge (type 'exit' to quit)\n"
        f"Persistent Session ID: {session.id}\n\n"
    )

    try:
        while True:
            user_input = input("You > ").strip()
            if not user_input:
                continue
            if user_input.lower() in {"exit", "quit"}:
                break

            with start_span(
                "tripcraft.cli.turn",
                attributes={"session.id": session.id, "user.id": user_id},
            ):
                message = types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=user_input)],
                )
                async for event in runner.run_async(
                    user_id=user_id,
                    session_id=session.id,
                    new_message=message,
                ):
                    if event.content and event.content.parts:
                        for part in event.content.parts:
                            if getattr(part, "text", None):
                                sys.stdout.write(
                                    f"\n[{event.author}] {part.text}\n"
                                )
                            elif getattr(part, "function_call", None):
                                fc = part.function_call
                                if fc.name == "adk_request_confirmation":
                                    sys.stdout.write(
                                        "\n[HITL CONFIRMATION REQUIRED] "
                                        f"Action payload: {fc.args}\n"
                                    )
    finally:
        await get_memory_consolidator().drain()
        logger.info("cli_session_closed", session_id=session.id)


if __name__ == "__main__":
    asyncio.run(run_interactive_cli())
