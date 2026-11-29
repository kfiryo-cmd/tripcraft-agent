"""Unit tests for Secret Manager, Strategic Model Routing, HITL thresholds, and ADK topology."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from tripcraft_agent.config import (
    ModelRouter,
    SecretManagerResolver,
    TaskCategory,
    TripCraftSettings,
)


def test_secret_manager_resolver_fetches_and_caches_without_hardcoding() -> None:
    """SecretManagerResolver calls GCP Secret Manager once and caches within TTL."""
    calls: list[dict[str, str]] = []

    class FakeSecretClient:
        def access_secret_version(self, request: dict[str, str]) -> Any:
            calls.append(request)
            return SimpleNamespace(payload=SimpleNamespace(data=b"resolved-synthetic-token"))

    resolver = SecretManagerResolver(
        project_id="demo-project",
        use_secret_manager=True,
        cache_ttl_seconds=60,
        client=FakeSecretClient(),
    )

    first = resolver.get_secret("tripcraft-google-api-key")
    second = resolver.get_secret("tripcraft-google-api-key")

    assert first == "resolved-synthetic-token"
    assert second == "resolved-synthetic-token"
    assert len(calls) == 1
    assert (
        calls[0]["name"]
        == "projects/demo-project/secrets/tripcraft-google-api-key/versions/latest"
    )


def test_strategic_model_routing_assigns_flash_and_pro_appropriately() -> None:
    """Fast tasks route to Flash; complex multi-city itinerary architecture routes to Pro."""
    router = ModelRouter(
        fast_model="gemini-2.5-flash",
        reasoning_model="gemini-2.5-pro",
    )

    assert router.model_for_task(TaskCategory.TRIAGE_COORDINATOR) == "gemini-2.5-flash"
    assert router.model_for_task(TaskCategory.FLIGHT_RESEARCH) == "gemini-2.5-flash"
    assert router.model_for_task(TaskCategory.HOTEL_RESEARCH) == "gemini-2.5-flash"
    assert router.model_for_task(TaskCategory.SELF_EVAL_CRITIC) == "gemini-2.5-flash"
    assert router.model_for_task(TaskCategory.HISTORY_COMPACTION) == "gemini-2.5-flash"
    assert router.model_for_task(TaskCategory.ITINERARY_PLANNING) == "gemini-2.5-pro"

    assert (
        router.select_for_complexity(
            num_cities=2,
            has_budget_constraints=True,
            requires_multi_leg_optimization=True,
        )
        == "gemini-2.5-pro"
    )
    assert (
        router.select_for_complexity(
            num_cities=1,
            has_budget_constraints=False,
            requires_multi_leg_optimization=False,
        )
        == "gemini-2.5-flash"
    )


def test_hitl_conditional_threshold_and_adk_multi_agent_topology() -> None:
    """Verify HITL deposit rules and full ADK App / multi-agent graph construction."""
    from google.adk.agents import LoopAgent, ParallelAgent, SequentialAgent

    from tripcraft_agent.agent import build_tripcraft_app
    from tripcraft_agent.tools.booking_tools import (
        cancel_confirmed_reservation_tool,
        charge_hotel_booking_deposit_tool,
        requires_hotel_deposit_confirmation,
        reserve_flight_itinerary_tool,
    )

    # Low refundable deposit (< $200) does NOT pause; >= $200 OR non-refundable ALWAYS pauses
    assert (
        requires_hotel_deposit_confirmation(
            hotel_id="HTL-OPO-01",
            check_in_date="2026-09-10",
            check_out_date="2026-09-12",
            traveler_alias="Alex M.",
            deposit_amount_usd=155.0,
            is_non_refundable=False,
        )
        is False
    )
    assert (
        requires_hotel_deposit_confirmation(
            hotel_id="HTL-TYO-01",
            check_in_date="2026-05-11",
            check_out_date="2026-05-14",
            traveler_alias="Alex M.",
            deposit_amount_usd=215.0,
            is_non_refundable=False,
        )
        is True
    )
    assert (
        requires_hotel_deposit_confirmation(
            hotel_id="HTL-KYO-01",
            check_in_date="2026-05-14",
            check_out_date="2026-05-16",
            traveler_alias="Alex M.",
            deposit_amount_usd=100.0,
            is_non_refundable=True,
        )
        is True
    )

    assert reserve_flight_itinerary_tool._require_confirmation is True
    assert cancel_confirmed_reservation_tool._require_confirmation is True
    assert callable(charge_hotel_booking_deposit_tool._require_confirmation)

    # Verify full ADK App wiring: compaction, caching, resumability, plugins, multi-agent hierarchy
    cfg = TripCraftSettings(otel_exporter_mode="noop")
    app = build_tripcraft_app(cfg)

    assert app.events_compaction_config is not None
    assert app.context_cache_config is not None
    assert app.resumability_config is not None
    assert app.resumability_config.is_resumable is True
    assert len(app.plugins) >= 2

    root = app.root_agent
    sub_by_name = {a.name: a for a in root.sub_agents}
    assert "itinerary_planning_pipeline" in sub_by_name
    assert "booking_execution_agent" in sub_by_name

    pipeline = sub_by_name["itinerary_planning_pipeline"]
    assert isinstance(pipeline, SequentialAgent)
    assert isinstance(pipeline.sub_agents[0], ParallelAgent)
    assert isinstance(pipeline.sub_agents[1], LoopAgent)
    assert pipeline.sub_agents[1].sub_agents[0].model == "gemini-2.5-pro"
    assert pipeline.sub_agents[1].sub_agents[1].model == "gemini-2.5-flash"
