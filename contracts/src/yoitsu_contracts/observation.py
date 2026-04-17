"""Observation analyzer protocol for yoitsu-v2 bundles.

A bundle's observations/*.py module must expose analyze() at module level.
The Coordinator calls this in the post-success soft phase after a Job completes.

Example (bundle/observations/tool_repetition.py):

    from collections import Counter

    def analyze(*, events: list[dict], job_id: str) -> dict | list[dict] | None:
        tool_calls = [e for e in events if e.get("type") == "agent.tool.called"]
        counts = Counter(e["data"].get("tool_name", "") for e in tool_calls)
        repetitions = {k: v for k, v in counts.items() if v > 3}
        if repetitions:
            return {"repetitions": repetitions, "total_tool_calls": len(tool_calls)}
        return None

The returned dict (or each dict in a returned list) is merged into the
observation event's data field by the Coordinator.
"""

from __future__ import annotations

from typing import Protocol


class AnalyzerProtocol(Protocol):
    """Protocol that a bundle observation analyzer module must satisfy."""

    def analyze(
        self,
        *,
        events: list[dict],
        job_id: str,
    ) -> dict | list[dict] | None:
        """Analyze events for this job.

        Returns:
          - dict: single observation data payload
          - list[dict]: multiple observation payloads
          - None: no observation to emit
        """
        ...
