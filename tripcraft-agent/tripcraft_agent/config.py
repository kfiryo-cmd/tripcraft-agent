"""Configuration, Secret Manager integration, and Strategic Model Routing for TripCraft.

This module centralizes runtime settings, resolves sensitive credentials through
Google Cloud Secret Manager (with an explicit environment-variable fallback for
local development), and defines the strategic model routing policy that assigns
Gemini Flash to latency-sensitive tasks and Gemini Pro to complex multi-city
planning and constraint optimization.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Protocol

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    # python-dotenv is optional in minimal test environments
    pass


class ModelTier(str, Enum):
    """Logical model capability tiers used for strategic model routing."""

    FAST = "fast"
    REASONING = "reasoning"


class TaskCategory(str, Enum):
    """Agent task categories mapped to optimal Gemini model tiers."""

    TRIAGE_COORDINATOR = "triage_coordinator"
    FLIGHT_RESEARCH = "flight_research"
    HOTEL_RESEARCH = "hotel_research"
    DESTINATION_RAG = "destination_rag"
    ITINERARY_PLANNING = "itinerary_planning"
    SELF_EVAL_CRITIC = "self_eval_critic"
    LOOP_GATEKEEPER = "loop_gatekeeper"
    STRUCTURED_FORMATTING = "structured_formatting"
    BOOKING_EXECUTION = "booking_execution"
    HISTORY_COMPACTION = "history_compaction"


# Explicit routing policy: reserve Pro for multi-constraint itinerary synthesis;
# route fast classification, parallel retrieval, formatting, and compaction to Flash.
TASK_MODEL_TIER_MAP: dict[TaskCategory, ModelTier] = {
    TaskCategory.TRIAGE_COORDINATOR: ModelTier.FAST,
    TaskCategory.FLIGHT_RESEARCH: ModelTier.FAST,
    TaskCategory.HOTEL_RESEARCH: ModelTier.FAST,
    TaskCategory.DESTINATION_RAG: ModelTier.FAST,
    TaskCategory.ITINERARY_PLANNING: ModelTier.REASONING,
    TaskCategory.SELF_EVAL_CRITIC: ModelTier.FAST,
    TaskCategory.LOOP_GATEKEEPER: ModelTier.FAST,
    TaskCategory.STRUCTURED_FORMATTING: ModelTier.FAST,
    TaskCategory.BOOKING_EXECUTION: ModelTier.FAST,
    TaskCategory.HISTORY_COMPACTION: ModelTier.FAST,
}


class SecretClientProtocol(Protocol):
    """Minimal protocol for Google Cloud Secret Manager client injection/testing."""

    def access_secret_version(self, request: dict[str, str]) -> object: ...


class SecretManagerResolver:
    """Secure secret loader backed by Google Cloud Secret Manager.

    Secrets are never hardcoded. In production (`use_secret_manager=True`),
    values are fetched on demand from Secret Manager and cached in memory for a
    short TTL. In local mode, values are read from environment variables.
    """

    def __init__(
        self,
        project_id: str | None = None,
        use_secret_manager: bool = False,
        cache_ttl_seconds: int = 300,
        client: SecretClientProtocol | None = None,
    ) -> None:
        self._project_id = project_id
        self._use_secret_manager = use_secret_manager
        self._cache_ttl_seconds = cache_ttl_seconds
        self._client = client
        self._cache: dict[str, tuple[str, float]] = {}

    def _get_client(self) -> SecretClientProtocol:
        if self._client is None:
            from google.cloud import secretmanager

            self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def get_secret(
        self,
        secret_id: str,
        env_var_fallback: str | None = None,
        version: str = "latest",
    ) -> str | None:
        """Resolve a secret from Google Cloud Secret Manager or environment fallback.

        Args:
            secret_id: The Secret Manager secret name (e.g., `tripcraft-google-api-key`).
            env_var_fallback: Optional environment variable checked in local mode or if
                Secret Manager is disabled.
            version: Secret version identifier (defaults to `"latest"`).

        Returns:
            The resolved secret string, or `None` if unavailable.
        """
        cache_key = f"{secret_id}:{version}"
        now = time.monotonic()
        cached = self._cache.get(cache_key)
        if cached is not None and cached[1] > now:
            return cached[0]

        if self._use_secret_manager and self._project_id:
            client = self._get_client()
            resource_name = (
                f"projects/{self._project_id}/secrets/{secret_id}/versions/{version}"
            )
            response = client.access_secret_version(request={"name": resource_name})
            payload_bytes: bytes = response.payload.data  # type: ignore[attr-defined]
            secret_value = payload_bytes.decode("utf-8").strip()
            self._cache[cache_key] = (secret_value, now + self._cache_ttl_seconds)
            return secret_value

        if env_var_fallback:
            value = os.environ.get(env_var_fallback)
            if value:
                self._cache[cache_key] = (value, now + self._cache_ttl_seconds)
                return value
        return None


@dataclass(frozen=True)
class ModelRouter:
    """Routes each agent role or request complexity to the optimal Gemini model."""

    fast_model: str = "gemini-2.5-flash"
    reasoning_model: str = "gemini-2.5-pro"

    def model_for_task(self, task: TaskCategory) -> str:
        """Return the configured model name for a specific agent task category."""
        tier = TASK_MODEL_TIER_MAP[task]
        return self.reasoning_model if tier == ModelTier.REASONING else self.fast_model

    def select_for_complexity(
        self,
        *,
        num_cities: int,
        has_budget_constraints: bool,
        requires_multi_leg_optimization: bool,
    ) -> str:
        """Dynamically select Flash vs. Pro based on trip planning complexity."""
        if num_cities >= 2 or (has_budget_constraints and requires_multi_leg_optimization):
            return self.reasoning_model
        return self.fast_model


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class TripCraftSettings:
    """Immutable application settings for TripCraft."""

    env: str = "local"
    gcp_project: str | None = None
    gcp_location: str = "us-central1"
    use_vertex_ai: bool = False
    use_secret_manager: bool = False
    google_api_key_secret_id: str = "tripcraft-google-api-key"
    session_db_url_secret_id: str = "tripcraft-session-db-url"
    fast_model: str = "gemini-2.5-flash"
    reasoning_model: str = "gemini-2.5-pro"
    session_db_url: str = "sqlite+aiosqlite:///./data/tripcraft_sessions.db"
    knowledge_db_path: str = "./data/tripcraft_knowledge.db"
    memory_db_path: str = "./data/tripcraft_memory.db"
    agent_engine_id: str | None = None
    log_level: str = "INFO"
    otel_exporter_mode: str = "console"
    enable_cloud_dlp: bool = False
    model_armor_prompt_template: str | None = None
    model_armor_response_template: str | None = None
    hitl_hotel_deposit_threshold_usd: float = 200.0
    max_single_booking_usd: float = 10000.0
    compaction_interval: int = 4
    compaction_overlap_size: int = 1
    context_cache_min_tokens: int = 2048
    context_cache_ttl_seconds: int = 600
    secret_resolver: SecretManagerResolver = field(init=False, repr=False, compare=False)
    model_router: ModelRouter = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        resolver = SecretManagerResolver(
            project_id=self.gcp_project,
            use_secret_manager=self.use_secret_manager,
        )
        router = ModelRouter(
            fast_model=self.fast_model,
            reasoning_model=self.reasoning_model,
        )
        object.__setattr__(self, "secret_resolver", resolver)
        object.__setattr__(self, "model_router", router)

    def ensure_data_dirs(self) -> None:
        """Create local data directories for SQLite session/memory/vector databases."""
        for path_str in (self.knowledge_db_path, self.memory_db_path):
            Path(path_str).expanduser().parent.mkdir(parents=True, exist_ok=True)
        if self.session_db_url.startswith("sqlite") and ":///" in self.session_db_url:
            db_file = self.session_db_url.split(":///", 1)[1]
            if db_file and db_file != ":memory:":
                Path(db_file).expanduser().parent.mkdir(parents=True, exist_ok=True)

    def resolve_session_db_url(self) -> str:
        """Return the session database URL, loading from Secret Manager when enabled."""
        resolved = self.secret_resolver.get_secret(
            secret_id=self.session_db_url_secret_id,
            env_var_fallback="SESSION_DB_URL",
        )
        return resolved or self.session_db_url

    def bootstrap_api_credentials(self) -> None:
        """Inject credentials from Secret Manager into runtime env without hardcoding."""
        if self.use_vertex_ai:
            return
        if not os.environ.get("GOOGLE_API_KEY"):
            key = self.secret_resolver.get_secret(
                secret_id=self.google_api_key_secret_id,
                env_var_fallback="GOOGLE_API_KEY",
            )
            if key:
                os.environ["GOOGLE_API_KEY"] = key

    @classmethod
    def from_env(cls) -> TripCraftSettings:
        """Build `TripCraftSettings` from environment variables."""
        return cls(
            env=os.environ.get("TRIPCRAFT_ENV", "local"),
            gcp_project=os.environ.get("GOOGLE_CLOUD_PROJECT") or None,
            gcp_location=os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"),
            use_vertex_ai=_parse_bool(os.environ.get("GOOGLE_GENAI_USE_VERTEXAI"), False),
            use_secret_manager=_parse_bool(os.environ.get("USE_SECRET_MANAGER"), False),
            google_api_key_secret_id=os.environ.get(
                "GOOGLE_API_KEY_SECRET_ID", "tripcraft-google-api-key"
            ),
            session_db_url_secret_id=os.environ.get(
                "SESSION_DB_URL_SECRET_ID", "tripcraft-session-db-url"
            ),
            fast_model=os.environ.get("TRIPCRAFT_FAST_MODEL", "gemini-2.5-flash"),
            reasoning_model=os.environ.get("TRIPCRAFT_REASONING_MODEL", "gemini-2.5-pro"),
            session_db_url=os.environ.get(
                "SESSION_DB_URL", "sqlite+aiosqlite:///./data/tripcraft_sessions.db"
            ),
            knowledge_db_path=os.environ.get(
                "KNOWLEDGE_DB_PATH", "./data/tripcraft_knowledge.db"
            ),
            memory_db_path=os.environ.get("MEMORY_DB_PATH", "./data/tripcraft_memory.db"),
            agent_engine_id=os.environ.get("AGENT_ENGINE_ID") or None,
            log_level=os.environ.get("LOG_LEVEL", "INFO"),
            otel_exporter_mode=os.environ.get("OTEL_EXPORTER_MODE", "console"),
            enable_cloud_dlp=_parse_bool(os.environ.get("ENABLE_CLOUD_DLP"), False),
            model_armor_prompt_template=(
                os.environ.get("MODEL_ARMOR_PROMPT_TEMPLATE") or None
            ),
            model_armor_response_template=(
                os.environ.get("MODEL_ARMOR_RESPONSE_TEMPLATE") or None
            ),
            hitl_hotel_deposit_threshold_usd=float(
                os.environ.get("HITL_HOTEL_DEPOSIT_THRESHOLD_USD", "200.0")
            ),
            max_single_booking_usd=float(
                os.environ.get("MAX_SINGLE_BOOKING_USD", "10000.0")
            ),
        )


settings = TripCraftSettings.from_env()
