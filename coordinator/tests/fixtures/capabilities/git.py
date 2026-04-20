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

from coordinator.git_ops import create_pull_request, git_checkout_work_branch
from yoitsu_contracts.capability import CapabilityContext, CapabilityResult, EventSpec

logger = logging.getLogger(__name__)


class GitCapabilityConfig:
    """Configuration for git capability."""
    push_roles = ("worker", "architect")


def setup(ctx: CapabilityContext) -> CapabilityResult:
    """Clone target repo."""
    events: list[EventSpec] = []

    if not ctx.workspace_path:
        return CapabilityResult(
            ok=False,
            events=events,
            error="workspace_path not provided",
        )

    if not ctx.workspace_repo:
        return CapabilityResult(
            ok=False,
            events=events,
            error="workspace_repo not provided",
        )

    branch_name = git_checkout_work_branch(ctx.workspace_path, ctx.job_id)

    events.append(EventSpec(
        type="coordinator.capability.completed",
        data={
            "job_id": ctx.job_id,
            "name": "git",
            "phase": "setup",
            "details": {
                "action": "cloned",
                "workspace_repo": ctx.workspace_repo,
                "branch": branch_name,
            },
        },
    ))

    return CapabilityResult(ok=True, events=events)


def finalize(ctx: CapabilityContext) -> CapabilityResult:
    """Push target changes if role permits."""
    events: list[EventSpec] = []

    if not ctx.workspace_path or not ctx.workspace_repo:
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

    branch_name = f"job/{ctx.job_id}"
    events.append(EventSpec(
        type="coordinator.capability.completed",
        data={
            "job_id": ctx.job_id,
            "name": "git",
            "phase": "finalize",
            "details": {
                "action": "pushed",
                "workspace_repo": ctx.workspace_repo,
                "branch": branch_name,
            },
        },
    ))

    pr = create_pull_request(
        remote_url=ctx.workspace_repo,
        head=branch_name,
        base="main",
        title=f"[{ctx.job_id}] Automated changes",
        body=(ctx.agent_result.summary if ctx.agent_result else "Automated changes from coordinator job."),
    )
    events.append(EventSpec(
        type="coordinator.capability.completed",
        data={
            "job_id": ctx.job_id,
            "name": "git.pr_opened",
            "phase": "finalize",
            "pr_url": pr["html_url"],
            "pr_number": pr["number"],
            "details": {
                "action": "pr_opened",
                "workspace_repo": ctx.workspace_repo,
                "branch": branch_name,
                "base": "main",
            },
        },
    ))

    return CapabilityResult(ok=True, events=events)
