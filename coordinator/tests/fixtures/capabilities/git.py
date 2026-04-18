"""Git capability fixture for contract testing.

This is a minimal example capability used by coordinator tests to verify
the capability contract works correctly. Real bundles should copy this
pattern and customize behavior.

Events emitted:
- capability.git.cloned: target repo cloned
- capability.git.pushed: target changes pushed
"""
from __future__ import annotations

import logging

from coordinator.capability import CapabilityContext, CapabilityResult, EventSpec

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

    # In real capability, would call git_clone here
    events.append(EventSpec(
        type="capability.git.cloned",
        data={
            "job_id": ctx.job_id,
            "target_repo": ctx.target_repo,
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
            type="capability.git.push_skipped",
            data={"job_id": ctx.job_id, "role": ctx.role},
        ))
        return CapabilityResult(ok=True, events=events)

    # In real capability, would call git_push here
    events.append(EventSpec(
        type="capability.git.pushed",
        data={"job_id": ctx.job_id, "target_repo": ctx.target_repo},
    ))

    return CapabilityResult(ok=True, events=events)