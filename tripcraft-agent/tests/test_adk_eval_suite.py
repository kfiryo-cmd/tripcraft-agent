"""Automated evaluation harness and repository secret/hygiene regression tests."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from evals.run_eval import EVAL_SET_PATH, TEST_CONFIG_PATH, run_offline_evaluation

REPO_ROOT = Path(__file__).resolve().parent.parent

# Prevent accidental publication of API keys or internal URLs
FORBIDDEN_SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z\-_]{35}"),
    re.compile(r"sk-[A-Za-z0-9]{32,}"),
    re.compile(r"-----BEGIN (RSA |EC |)PRIVATE KEY-----"),
    re.compile(r"corp\.google\.com"),
    re.compile(r"googleplex\.com"),
]


def test_offline_golden_evaluation_suite_passes() -> None:
    """Run deterministic regression checks against `evals/tripcraft_golden.evalset.json`."""
    assert EVAL_SET_PATH.exists()
    assert TEST_CONFIG_PATH.exists()
    passed, total = run_offline_evaluation()
    assert total >= 6
    assert passed == total


def test_repository_contains_no_hardcoded_secrets_or_internal_urls() -> None:
    """Static security check ensuring public repository hygiene."""
    scanned = 0
    for ext in ("*.py", "*.tf", "*.yml", "*.yaml", "*.json", "*.md", "*.toml"):
        for path in REPO_ROOT.rglob(ext):
            if any(part.startswith(".") and part != ".github" for part in path.parts):
                continue
            if path.name == "test_adk_eval_suite.py":
                continue
            text = path.read_text(encoding="utf-8")
            scanned += 1
            for pattern in FORBIDDEN_SECRET_PATTERNS:
                assert pattern.search(text) is None, (
                    f"Forbidden secret or internal reference matched {pattern.pattern} in {path}"
                )
    assert scanned > 15


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_ADK_EVAL", "false").lower() != "true",
    reason="Set RUN_LIVE_ADK_EVAL=true with valid Gemini/Vertex AI credentials to run live ADK evals.",
)
async def test_live_adk_agent_evaluator() -> None:
    """Execute full Google ADK `AgentEvaluator` against the golden dataset."""
    from google.adk.evaluation.agent_evaluator import AgentEvaluator

    await AgentEvaluator.evaluate(
        agent_module="tripcraft_agent.agent",
        eval_dataset_file_path_or_dir=str(EVAL_SET_PATH),
    )
