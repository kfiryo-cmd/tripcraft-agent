"""Unit tests for Context & Memory: persistent vector store, compaction, and async consolidation."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from tripcraft_agent.memory.async_memory import (
    AsyncMemoryConsolidator,
    TravelerMemoryStore,
)
from tripcraft_agent.memory.session_store import (
    PersistentDestinationVectorStore,
    SlidingWindowCompactor,
)


def test_persistent_destination_vector_store_retrieves_semantically_across_restarts(
    tmp_path: Path,
) -> None:
    """Curated guides persist in SQLite and rank relevant results via vector cosine similarity."""
    db_file = str(tmp_path / "knowledge.db")
    store_first = PersistentDestinationVectorStore(db_path=db_file)
    store_first.upsert_document(
        doc_id="guide-custom-kyoto",
        city="Kyoto",
        category="dining",
        title="Plant-Based Matcha & Ramen Walk",
        content="Try organic matcha tea houses and sesame vegan ramen near Philosopher's Path.",
    )

    # Re-open fresh instance pointing at the same SQLite DB to prove durability
    store_reloaded = PersistentDestinationVectorStore(db_path=db_file)
    hits = store_reloaded.semantic_search(
        query="Shinkansen bullet train from Tokyo to Kyoto",
        city="Tokyo",
        top_k=2,
    )
    assert len(hits) >= 1
    assert hits[0]["doc_id"] == "guide-tyo-transit"
    assert hits[0]["similarity_score"] > 0.0

    custom_hits = store_reloaded.semantic_search(
        query="matcha tea and vegan ramen",
        city="Kyoto",
        top_k=2,
    )
    assert any(h["doc_id"] == "guide-custom-kyoto" for h in custom_hits)


def test_sliding_window_compactor_compresses_bloated_history() -> None:
    """When token budget is exceeded, older turns compact into a summary preserving recent turns."""
    compactor = SlidingWindowCompactor(max_tokens=200, retain_recent_turns=2)
    long_turns = [
        {"role": "user", "content": f"Turn {i}: " + ("multi-city Japan travel details " * 12)}
        for i in range(6)
    ]
    compacted = compactor.compact_turns(long_turns)

    assert len(compacted) == 3  # 1 summary + 2 retained recent turns
    assert compacted[0]["role"] == "system"
    assert "Compacted history summary of 4 earlier turns" in compacted[0]["content"]
    assert compacted[-1]["content"].startswith("Turn 5:")


@pytest.mark.asyncio
async def test_async_memory_consolidator_runs_non_blocking_and_scrubs_pii(
    tmp_path: Path,
) -> None:
    """Async background tasks extract traveler preferences and redact PII before persistence."""
    memory_db = str(tmp_path / "memory.db")
    store = TravelerMemoryStore(db_path=memory_db)
    consolidator = AsyncMemoryConsolidator(store=store)

    task = consolidator.schedule_session_consolidation(
        user_id="traveler-42",
        utterances=[
            "I am vegetarian and always pick an aisle seat. Email me at leak@example.com.",
            "I also love staying in a quiet boutique hotel.",
        ],
    )
    assert isinstance(task, asyncio.Task)

    # Wait for background task completion
    await consolidator.drain()

    # Re-open from disk to verify persistence and PII scrubbing
    reloaded = TravelerMemoryStore(db_path=memory_db)
    memories = reloaded.recall_memories(user_id="traveler-42", top_k=10)
    categories = {m["category"] for m in memories}
    assert {"dietary", "seat", "hotel_style"}.issubset(categories)

    for mem in memories:
        assert "leak@example.com" not in mem["content"]
        if "Email me" in mem["content"]:
            assert "[REDACTED_EMAIL]" in mem["content"]
