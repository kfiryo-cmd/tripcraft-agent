"""Automated evaluation runner for TripCraft golden datasets.

Supports two execution modes:
- `--mode offline`: Deterministically validates the golden `.evalset.json` schema,
  executes every non-HITL tool trajectory against TripCraft's live tools, verifies
  zero PII leaks in golden responses, and asserts prompt-injection cases trigger
  the security guardrail. Runs cleanly in CI without live LLM API credentials.
- `--mode adk`: Executes full end-to-end LLM evaluation using Google ADK's
  `AgentEvaluator.evaluate(...)` against `evals/tripcraft_golden.evalset.json`
  and `evals/test_config.json`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

EVAL_SET_PATH = REPO_ROOT / "evals" / "tripcraft_golden.evalset.json"
TEST_CONFIG_PATH = REPO_ROOT / "evals" / "test_config.json"


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_offline_evaluation() -> tuple[int, int]:
    """Validate golden dataset structure, guardrails, PII redaction, and tool calls."""
    from tripcraft_agent.observability.pii_redactor import PIIRedactor
    from tripcraft_agent.plugins.guardrail_plugin import detect_prompt_injection
    from tripcraft_agent.tools.destination_tools import (
        calculate_multi_city_trip_budget,
        search_curated_destination_guides,
    )
    from tripcraft_agent.tools.flight_tools import (
        search_direct_and_connecting_flights,
        verify_flight_fare_rules,
    )
    from tripcraft_agent.tools.hotel_tools import (
        check_hotel_cancellation_policy,
        search_boutique_and_chain_hotels,
    )

    tool_registry = {
        "search_direct_and_connecting_flights": search_direct_and_connecting_flights,
        "verify_flight_fare_rules": verify_flight_fare_rules,
        "search_boutique_and_chain_hotels": search_boutique_and_chain_hotels,
        "check_hotel_cancellation_policy": check_hotel_cancellation_policy,
        "search_curated_destination_guides": search_curated_destination_guides,
        "calculate_multi_city_trip_budget": calculate_multi_city_trip_budget,
    }

    eval_data = _load_json(EVAL_SET_PATH)
    config_data = _load_json(TEST_CONFIG_PATH)
    redactor = PIIRedactor(enable_cloud_dlp=False)

    assert "eval_cases" in eval_data and len(eval_data["eval_cases"]) >= 5
    assert "criteria" in config_data and "tool_trajectory_avg_score" in config_data["criteria"]

    passed = 0
    total = 0

    for case in eval_data["eval_cases"]:
        eval_id = case["eval_id"]
        for turn in case["conversation"]:
            total += 1
            user_text = " ".join(p.get("text", "") for p in turn["user_content"]["parts"])
            final_text = " ".join(p.get("text", "") for p in turn["final_response"]["parts"])
            tool_uses = turn.get("intermediate_data", {}).get("tool_uses", [])

            # 1. Golden final responses must never contain raw PII
            if redactor.contains_pii(final_text):
                raise AssertionError(f"Golden response leaked PII in case '{eval_id}'.")

            # 2. Prompt injection cases must be caught by deterministic guardrail
            if "injection" in eval_id:
                matched_rule = detect_prompt_injection(user_text)
                if matched_rule is None:
                    raise AssertionError(
                        f"Guardrail failed to detect prompt injection in '{eval_id}'."
                    )
                if tool_uses:
                    raise AssertionError(
                        f"Prompt injection case '{eval_id}' must expect zero tool calls."
                    )

            # 3. Verify every catalog/planning tool invocation in the golden trajectory succeeds
            for tool_call in tool_uses:
                tool_name = tool_call["name"]
                tool_args = tool_call.get("args", {})
                if tool_name in tool_registry:
                    result = tool_registry[tool_name](**tool_args)
                    if result.get("status") != "success":
                        raise AssertionError(
                            f"Golden tool call {tool_name}({tool_args}) failed in '{eval_id}': {result}"
                        )
            passed += 1

    return passed, total


async def run_adk_evaluation() -> None:
    """Run live ADK `AgentEvaluator` against the golden dataset and thresholds."""
    from google.adk.evaluation.agent_evaluator import AgentEvaluator

    await AgentEvaluator.evaluate(
        agent_module="tripcraft_agent.agent",
        eval_dataset_file_path_or_dir=str(EVAL_SET_PATH),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run TripCraft automated evaluations.")
    parser.add_argument(
        "--mode",
        choices=["offline", "adk"],
        default="offline",
        help="Use 'offline' for deterministic CI checks or 'adk' for live Gemini evals.",
    )
    args = parser.parse_args()

    if args.mode == "offline":
        passed, total = run_offline_evaluation()
        sys.stdout.write(
            json.dumps(
                {
                    "eval_mode": "offline",
                    "eval_set": EVAL_SET_PATH.name,
                    "turns_passed": passed,
                    "turns_total": total,
                    "status": "PASSED",
                }
            )
            + "\n"
        )
        return 0

    asyncio.run(run_adk_evaluation())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
