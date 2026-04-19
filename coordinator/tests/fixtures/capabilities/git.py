"""Git capability fixture for contract testing.

Minimal example capability used by coordinator tests to verify the
capability contract works correctly. Real bundles should copy this pattern.

Per event-taxonomy.md §3.5, all capability events use the canonical
`coordinator.capability.completed` / `coordinator.capability.failed`
types, with the capability name and sub-semantics routed through the
data payload (`name`, `phase`, `details`).
"""
from __future__ import annotations

import logging

from yoitsu_contracts.capability import CapabilityContext, CapabilityResult, EventSpec

logger = logging.getLogger(__name__)


class GitCapabilityConfig:
    """Configuration for git capability."""
    push_roles = ("worker", "architect")


def setup(ctx: CapabilityContext) -> CapabilityResult:
    """Clone target repo."""
    events: list[EventSpec] = []

    if not ctx.target_path:
        return CapabilityResult(
            ok=False,
            events=events,
            error="target_path not provided",
        )

    if not ctx.target_repo:
        return CapabilityResult(
            ok=False,
            events=events,
            error="target_repo not provided",
        )

    events.append(EventSpec(
        type="coordinator.capability.completed",
        data={
            "job_id": ctx.job_id,
            "name": "git",
            "phase": "setup",
            "details": {
                "action": "cloned",
                "target_repo": ctx.target_repo,
            },
        },
    ))

    return CapabilityResult(ok=True, events=events)


def finalize(ctx: CapabilityContext) -> CapabilityResult:
    """Push target changes if role permits."""
    events: list[EventSpec] = []

    if not ctx.target_path or not ctx.target_repo:
        return CapabilityResult(ok=True, events=events)

    config = GitCapabilityConfig()
    if ctx.role not in config.push_roles:
        events.append(EventSpec(
            type="coordinator.capability.completed",
            data={
                "job_id": ctx.job_id,
                "name": "git",
                "phase": "finalize",
                "details": {
                    "skipped": True,
                    "reason": f"role {ctx.role!r} not in push_roles",
                    "role": ctx.role,
                },
            },
        ))
        return CapabilityResult(ok=True, events=events)

    events.append(EventSpec(
        type="coordinator.capability.completed",
        data={
            "job_id": ctx.job_id,
            "name": "git",
            "phase": "finalize",
            "details": {
                "action": "pushed",
                "target_repo": ctx.target_repo,
            },
        },
    ))

    return CapabilityResult(ok=True, events=events)
