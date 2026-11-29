"""Non-blocking asynchronous memory consolidation and persistent preference store.

Expensive memory extraction, PII scrubbing, and long-term consolidation run as
background `asyncio.Task` operations triggered from ADK `after_agent_callback`
so the traveler never experiences UI blocking at the end of a turn.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tripcraft_agent.config import settings
from tripcraft_agent.memory.session_store import compute_text_embedding, cosine_similarity
from tripcraft_agent.observability.logging_config import get_logger
from tripcraft_agent.observability.pii_redactor import PIIRedactor, get_pii_redactor
from tripcraft_agent.observability.tracing import start_span

logger = get_logger("tripcraft.memory.async")

# Lightweight heuristic preference extractors for deterministic background consolidation
_PREFERENCE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("seat", re.compile(r"\b(aisle seat|window seat|extra legroom|front row)\b", re.IGNORECASE)),
    (
        "dietary",
        re.compile(
            r"\b(vegetarian|vegan|gluten[- ]free|halal|kosher|dairy[- ]free|nut allergy)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "hotel_style",
        re.compile(r"\b(boutique hotel|ryokan|eco lodge|quiet room|walkable)\b", re.IGNORECASE),
    ),
    (
        "pacing",
        re.compile(r"\b(relaxed pace|slow travel|early riser|no red[- ]eye)\b", re.IGNORECASE),
    ),
]


class TravelerMemoryStore:
    """Persistent SQLite long-term memory store for PII-scrubbed traveler preferences."""

    def __init__(
        self,
        db_path: str | None = None,
        redactor: PIIRedactor | None = None,
    ) -> None:
        self._db_path = db_path or settings.memory_db_path
        self._redactor = redactor or get_pii_redactor()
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
                CREATE TABLE IF NOT EXISTS traveler_memories (
                    memory_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    content TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, category, content)
                )
                """
            )

    def upsert_memory(self, *, user_id: str, category: str, raw_text: str) -> str:
        """Scrub PII and persist a consolidated traveler preference into SQLite."""
        scrubbed = self._redactor.redact_text(raw_text).strip()
        embedding = compute_text_embedding(f"{category} {scrubbed}")
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO traveler_memories (user_id, category, content, embedding_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, category, content)
                DO UPDATE SET embedding_json = excluded.embedding_json, updated_at = excluded.updated_at
                """,
                (user_id, category, scrubbed, json.dumps(embedding), now),
            )
        return scrubbed

    def recall_memories(
        self,
        *,
        user_id: str,
        query: str | None = None,
        top_k: int = 5,
    ) -> list[dict[str, Any]]:
        """Retrieve persisted memories for a user, ranked semantically when query is given."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT memory_id, user_id, category, content, embedding_json, updated_at
                FROM traveler_memories
                WHERE user_id = ?
                ORDER BY updated_at DESC
                """,
                (user_id,),
            ).fetchall()

        if not rows:
            return []

        if not query:
            return [
                {
                    "category": r["category"],
                    "content": r["content"],
                    "updated_at": r["updated_at"],
                    "similarity_score": 1.0,
                }
                for r in rows[:top_k]
            ]

        query_vec = compute_text_embedding(query)
        scored = [
            {
                "category": r["category"],
                "content": r["content"],
                "updated_at": r["updated_at"],
                "similarity_score": cosine_similarity(
                    query_vec, json.loads(r["embedding_json"])
                ),
            }
            for r in rows
        ]
        scored.sort(key=lambda item: item["similarity_score"], reverse=True)
        return scored[:top_k]


class AsyncMemoryConsolidator:
    """Dispatches memory consolidation onto background asyncio tasks to prevent UI blocking."""

    def __init__(
        self,
        store: TravelerMemoryStore | None = None,
        max_concurrent_tasks: int = 4,
    ) -> None:
        self.store = store or TravelerMemoryStore()
        self._semaphore = asyncio.Semaphore(max_concurrent_tasks)
        self._background_tasks: set[asyncio.Task[Any]] = set()

    def _track_task(self, task: asyncio.Task[Any]) -> None:
        self._background_tasks.add(task)
        task.add_done_callback(self._on_task_done)

    def _on_task_done(self, task: asyncio.Task[Any]) -> None:
        self._background_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.error(
                    "async_memory_consolidation_failed",
                    error_type=type(exc).__name__,
                    error=str(exc),
                )

    def schedule_preference_save(
        self,
        *,
        user_id: str,
        category: str,
        preference_text: str,
    ) -> str:
        """Scrub and persist a traveler preference asynchronously if an event loop is active."""
        scrubbed_preview = self.store._redactor.redact_text(preference_text).strip()

        async def _persist() -> None:
            async with self._semaphore:
                with start_span(
                    "tripcraft.memory.consolidate_preference",
                    attributes={"memory.category": category, "memory.user_id": user_id},
                ):
                    await asyncio.to_thread(
                        self.store.upsert_memory,
                        user_id=user_id,
                        category=category,
                        raw_text=preference_text,
                    )
                    logger.info(
                        "async_memory_preference_persisted",
                        user_id=user_id,
                        category=category,
                    )

        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(_persist())
            self._track_task(task)
        except RuntimeError:
            # Synchronous tool test path without an active event loop
            self.store.upsert_memory(
                user_id=user_id,
                category=category,
                raw_text=preference_text,
            )

        return scrubbed_preview

    def schedule_session_consolidation(
        self,
        *,
        user_id: str,
        utterances: list[str],
        memory_service: Any | None = None,
        session: Any | None = None,
    ) -> asyncio.Task[int] | None:
        """Launch non-blocking background extraction and ADK MemoryService ingestion."""

        async def _consolidate() -> int:
            async with self._semaphore:
                with start_span(
                    "tripcraft.memory.consolidate_session",
                    attributes={
                        "memory.user_id": user_id,
                        "memory.utterance_count": len(utterances),
                    },
                ):
                    saved_count = 0
                    for text in utterances:
                        for category, pattern in _PREFERENCE_PATTERNS:
                            for match in pattern.findall(text):
                                await asyncio.to_thread(
                                    self.store.upsert_memory,
                                    user_id=user_id,
                                    category=category,
                                    raw_text=f"Traveler prefers {match.lower()} (context: {text[:140]})",
                                )
                                saved_count += 1

                    if memory_service is not None and session is not None:
                        await memory_service.add_session_to_memory(session)

                    logger.info(
                        "async_session_memory_consolidated",
                        user_id=user_id,
                        preferences_extracted=saved_count,
                        synced_to_memory_service=bool(memory_service and session),
                    )
                    return saved_count

        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(_consolidate())
            self._track_task(task)
            return task
        except RuntimeError:
            return None

    async def drain(self) -> None:
        """Await all in-flight background memory consolidation tasks (for clean shutdown/tests)."""
        if self._background_tasks:
            await asyncio.gather(*list(self._background_tasks), return_exceptions=True)


_consolidator_singleton: AsyncMemoryConsolidator | None = None


def get_memory_consolidator(
    db_path: str | None = None,
) -> AsyncMemoryConsolidator:
    """Return the shared `AsyncMemoryConsolidator` instance."""
    global _consolidator_singleton
    if db_path is not None:
        return AsyncMemoryConsolidator(store=TravelerMemoryStore(db_path=db_path))
    if _consolidator_singleton is None:
        _consolidator_singleton = AsyncMemoryConsolidator()
    return _consolidator_singleton


async def schedule_post_turn_memory_consolidation(callback_context: Any) -> None:
    """ADK `after_agent_callback` that triggers non-blocking memory consolidation.

    Extracts durable traveler preferences and updates ADK `MemoryService` (e.g.,
    Vertex AI Memory Bank) in a background `asyncio.Task` so the turn finishes
    immediately without waiting for memory I/O or LLM summarization.
    """
    inv_ctx = getattr(callback_context, "_invocation_context", None)
    if inv_ctx is None:
        return None

    session = getattr(inv_ctx, "session", None)
    memory_service = getattr(inv_ctx, "memory_service", None)
    if session is None:
        return None

    utterances: list[str] = []
    for event in getattr(session, "events", [])[-6:]:
        content = getattr(event, "content", None)
        if content is None or getattr(content, "role", None) != "user":
            continue
        for part in getattr(content, "parts", []) or []:
            text = getattr(part, "text", None)
            if text:
                utterances.append(text)

    if utterances:
        consolidator = get_memory_consolidator()
        consolidator.schedule_session_consolidation(
            user_id=str(getattr(session, "user_id", "default_traveler")),
            utterances=utterances,
            memory_service=memory_service,
            session=session,
        )
    return None
