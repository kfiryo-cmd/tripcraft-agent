"""Persistent session services, SQLite vector store, and sliding-window compaction.

Provides:
1. `create_session_service`: Persistent ADK `DatabaseSessionService` (SQLite locally,
   Cloud SQL PostgreSQL in GCP) or `VertexAiSessionService` when Agent Engine is configured.
2. `create_memory_service`: ADK `VertexAiMemoryBankService` (production GCP) with local
   fallback to `InMemoryMemoryService` paired with SQLite `TravelerMemoryStore`.
3. `PersistentDestinationVectorStore`: SQLite-backed vector index storing normalized
   dense feature embeddings for semantic cosine-similarity retrieval of curated travel guides.
4. `SlidingWindowCompactor`: Deterministic token-budget sliding-window compaction helper
   complementing ADK's native `EventsCompactionConfig` and `ContextCacheConfig`.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from pathlib import Path
from typing import Any

from tripcraft_agent.config import TripCraftSettings, settings
from tripcraft_agent.data.catalog import CURATED_DESTINATION_GUIDES
from tripcraft_agent.observability.tracing import start_span

VECTOR_DIMENSIONS = 128
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def compute_text_embedding(text: str, dimensions: int = VECTOR_DIMENSIONS) -> list[float]:
    """Compute a deterministic L2-normalized dense vector embedding via feature hashing.

    This lightweight embedding allows persistent SQLite vector search to run
    deterministically offline and in CI without requiring external embedding API keys.
    In GCP production deployments, swap this vector index for Vertex AI Vector Search
    or Vertex AI Search (`VertexAiSearchTool`).
    """
    vec = [0.0] * dimensions
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return vec

    # Include unigrams and character trigrams for robust semantic/fuzzy matching
    features: list[str] = list(tokens)
    for tok in tokens:
        if len(tok) >= 4:
            for idx in range(len(tok) - 2):
                features.append(f"3g:{tok[idx:idx + 3]}")

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        weight = 1.5 if not feat.startswith("3g:") else 0.5
        vec[bucket] += sign * weight

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        vec = [v / norm for v in vec]
    return vec


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity clamped to [0.0, 1.0] for two normalized vectors."""
    raw = sum(a * b for a, b in zip(vec_a, vec_b, strict=False))
    return round(max(0.0, min(1.0, raw)), 4)


class PersistentDestinationVectorStore:
    """Persistent SQLite-backed vector store for curated multi-city travel guides."""

    def __init__(self, db_path: str | None = None) -> None:
        self._db_path = db_path or settings.knowledge_db_path
        Path(self._db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._init_and_seed()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_and_seed(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS destination_vectors (
                    doc_id TEXT PRIMARY KEY,
                    city TEXT NOT NULL,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    embedding_json TEXT NOT NULL
                )
                """
            )
            existing_count = conn.execute(
                "SELECT COUNT(*) AS cnt FROM destination_vectors"
            ).fetchone()["cnt"]
            if existing_count == 0:
                for guide in CURATED_DESTINATION_GUIDES:
                    combined = (
                        f"{guide['city']} {guide['category']} {guide['title']} {guide['content']}"
                    )
                    embedding = compute_text_embedding(combined)
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO destination_vectors
                        (doc_id, city, category, title, content, embedding_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            guide["doc_id"],
                            guide["city"],
                            guide["category"],
                            guide["title"],
                            guide["content"],
                            json.dumps(embedding),
                        ),
                    )

    def upsert_document(
        self,
        *,
        doc_id: str,
        city: str,
        category: str,
        title: str,
        content: str,
    ) -> None:
        """Persist or update a destination knowledge document and its vector embedding."""
        embedding = compute_text_embedding(f"{city} {category} {title} {content}")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO destination_vectors
                (doc_id, city, category, title, content, embedding_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (doc_id, city, category, title, content, json.dumps(embedding)),
            )

    def semantic_search(
        self,
        *,
        query: str,
        city: str | None = None,
        top_k: int = 3,
    ) -> list[dict[str, Any]]:
        """Retrieve the top-k destination guides ranked by vector cosine similarity."""
        with start_span(
            "tripcraft.vector_store.search",
            attributes={"vector_store.city_filter": city or "all", "vector_store.top_k": top_k},
        ):
            query_vec = compute_text_embedding(f"{city or ''} {query}")
            sql = "SELECT doc_id, city, category, title, content, embedding_json FROM destination_vectors"
            params: tuple[Any, ...] = ()
            if city:
                sql += " WHERE LOWER(city) = LOWER(?)"
                params = (city.strip(),)

            with self._connect() as conn:
                rows = conn.execute(sql, params).fetchall()

            scored: list[dict[str, Any]] = []
            for row in rows:
                doc_vec = json.loads(row["embedding_json"])
                score = cosine_similarity(query_vec, doc_vec)
                scored.append(
                    {
                        "doc_id": row["doc_id"],
                        "city": row["city"],
                        "category": row["category"],
                        "title": row["title"],
                        "content": row["content"],
                        "similarity_score": score,
                    }
                )

            scored.sort(key=lambda item: item["similarity_score"], reverse=True)
            return scored[:top_k]


class SlidingWindowCompactor:
    """Token-budget sliding-window conversation compactor for context bloat control.

    Works alongside ADK's native `EventsCompactionConfig` (turn-based LLM summarization)
    and `ContextCacheConfig` (Gemini static prompt caching) to guarantee bounded prompt
    size even during long multi-city planning sessions.
    """

    def __init__(self, max_tokens: int = 6000, retain_recent_turns: int = 4) -> None:
        if max_tokens < 200:
            raise ValueError("max_tokens must be at least 200.")
        self.max_tokens = max_tokens
        self.retain_recent_turns = retain_recent_turns

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Approximate token count using standard 4-characters-per-token heuristic."""
        return max(1, (len(text) + 3) // 4)

    def compact_turns(self, turns: list[dict[str, str]]) -> list[dict[str, str]]:
        """Compact older turns into a concise summary block when token budget is exceeded."""
        total_tokens = sum(self.estimate_tokens(t.get("content", "")) for t in turns)
        if total_tokens <= self.max_tokens or len(turns) <= self.retain_recent_turns:
            return list(turns)

        older = turns[: -self.retain_recent_turns]
        recent = turns[-self.retain_recent_turns :]

        summary_lines = [
            f"- {turn.get('role', 'user')}: {turn.get('content', '')[:120].strip()}"
            for turn in older
        ]
        compacted_summary = {
            "role": "system",
            "content": (
                f"[Compacted history summary of {len(older)} earlier turns]\n"
                + "\n".join(summary_lines)
            ),
        }
        return [compacted_summary, *recent]


def create_session_service(cfg: TripCraftSettings | None = None) -> Any:
    """Create the configured persistent ADK SessionService.

    Uses `VertexAiSessionService` when deployed to Vertex AI Agent Engine, or
    `DatabaseSessionService` (SQLite locally / Cloud SQL PostgreSQL in GCP) for
    durable multi-turn session persistence across restarts.
    """
    active = cfg or settings
    active.ensure_data_dirs()

    if active.use_vertex_ai and active.agent_engine_id and active.gcp_project:
        from google.adk.sessions import VertexAiSessionService

        return VertexAiSessionService(
            project=active.gcp_project,
            location=active.gcp_location,
            agent_engine_id=active.agent_engine_id,
        )

    from google.adk.sessions import DatabaseSessionService

    return DatabaseSessionService(db_url=active.resolve_session_db_url())


def create_memory_service(cfg: TripCraftSettings | None = None) -> Any:
    """Create the configured ADK MemoryService.

    Uses `VertexAiMemoryBankService` in GCP Agent Engine deployments and falls back
    to `InMemoryMemoryService` locally (paired with persistent SQLite `TravelerMemoryStore`).
    """
    active = cfg or settings
    if active.use_vertex_ai and active.agent_engine_id and active.gcp_project:
        from google.adk.memory import VertexAiMemoryBankService

        return VertexAiMemoryBankService(
            project=active.gcp_project,
            location=active.gcp_location,
            agent_engine_id=active.agent_engine_id,
        )

    from google.adk.memory import InMemoryMemoryService

    return InMemoryMemoryService()


_vector_store_singleton: PersistentDestinationVectorStore | None = None


def get_destination_vector_store(
    db_path: str | None = None,
) -> PersistentDestinationVectorStore:
    """Return a shared `PersistentDestinationVectorStore` instance."""
    global _vector_store_singleton
    if db_path is not None:
        return PersistentDestinationVectorStore(db_path=db_path)
    if _vector_store_singleton is None:
        _vector_store_singleton = PersistentDestinationVectorStore()
    return _vector_store_singleton
