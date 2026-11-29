"""TripCraft multi-agent travel concierge package.

Follows standard Google ADK package layout so `adk web .`, `adk run tripcraft_agent`,
and `adk eval tripcraft_agent ...` automatically discover `agent.app` and `agent.root_agent`.
"""

from __future__ import annotations

try:
    from tripcraft_agent import agent
except ImportError:
    # Allows pure unit tests of schemas, redaction, or storage to run even when
    # optional ADK runtime dependencies are not installed in minimal environments.
    agent = None  # type: ignore[assignment]

__all__ = ["agent"]
