"""Pure-functional state machine for Trenni.

TrenniState is rebuilt from scratch by replaying all events (crash recovery).
apply(state, event) is the single reducer — it must be a pure function with
no side effects, callable during both live processing and full replay.
"""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal


@dataclass
class JobState:
    job_id: str
    task_id: str
    role: str
    bundle_url: str
    target_repo: str
    goal: str
    pod_id: str | None = None
    status: Literal["pending", "active", "completed", "failed", "indeterminate", "waiting", "rejected"] = "pending"
    cause: str | None = None   # "supervisor" | "finalize" | "agent"
    bundle_sha: str | None = None
    # In-batch dependency: list of sibling job_ids or roles this job waits for.
    # Used by Supervisor to enforce launch ordering within agent.job.requested batches.
    after: list[str] = field(default_factory=list)
    # Scheduling condition from the spawn descriptor.
    # "immediate" → queue at spawn time; others wait in Orchestrator pending set.
    condition: str = "immediate"
    # Wall-clock timestamp (time.time()) when the job entered the ready queue.
    # Persisted in supervisor.job.queued payload so replay restores the original value.
    # Used to compute wait_ms on dequeued events for scheduling latency metrics (§3.3).
    _queued_at: float = 0.0
    # Track which terminal events have arrived (for 3-layer synthesis)
    _seen_events: set[str] = field(default_factory=set, repr=False)


@dataclass
class TaskState:
    task_id: str
    goal: str
    bundle_url: str
    status: Literal["pending", "active", "completed", "failed"] = "pending"
    jobs: list[str] = field(default_factory=list)
    observation_count: int = 0
    last_review_spawned_ts: float = 0.0
    last_job_activity_ts: float = 0.0


@dataclass
class TrenniState:
    tasks: dict[str, TaskState] = field(default_factory=dict)
    jobs: dict[str, JobState] = field(default_factory=dict)
    # Per-bundle observation accumulation (keyed by bundle_url)
    bundle_observations: dict[str, int] = field(default_factory=dict)
    bundle_last_review: dict[str, float] = field(default_factory=dict)
    cursor: str | None = None


# Events that update task.last_job_activity_ts (any job lifecycle signal)
_JOB_ACTIVITY_EVENTS = frozenset({
    "supervisor.job.queued",
    "supervisor.job.dequeued",
    "supervisor.job.launched",
    "supervisor.job.failed",
    "supervisor.job.crashed",
    "coordinator.job.completed",
    "coordinator.job.failed",
    "agent.job.completed",
    "agent.job.failed",
})

# Events that signal a pod exited and need backfill check
_TERMINAL_EVENTS = frozenset({
    "supervisor.job.failed",
    "coordinator.job.failed",
    "coordinator.job.completed",
    "agent.job.failed",
    "agent.job.completed",
})

# Analyzer diagnostic events (don't count toward accumulation threshold)
_ANALYZER_DIAGNOSTICS = frozenset({
    "coordinator.analyzer.failed",
    "coordinator.stage.failed",
    "supervisor.job.crashed",
})


def apply(state: TrenniState, event: dict) -> TrenniState:
    """Reduce one event into state. Mutates state in place for performance.

    Must have no side effects — no network calls, no I/O, no randomness.
    """
    event_type: str = event.get("type", "")
    data: dict = event.get("data") or {}
    event_id: str = event.get("id", "")

    match event_type:
        case "trigger.manual.received" | "trigger.external.received":
            task_id = data.get("task_id", "")
            if task_id and task_id not in state.tasks:
                state.tasks[task_id] = TaskState(
                    task_id=task_id,
                    goal=data.get("goal", ""),
                    bundle_url=data.get("bundle_url", ""),
                )

        case "orchestrator.task.created":
            task_id = data.get("task_id", "")
            if task_id and task_id not in state.tasks:
                state.tasks[task_id] = TaskState(
                    task_id=task_id,
                    goal=data.get("goal", ""),
                    bundle_url=data.get("bundle", "") or data.get("bundle_url", ""),
                )

        case "orchestrator.task.completed":
            task_id = data.get("task_id", "")
            if task_id in state.tasks:
                state.tasks[task_id].status = "completed"

        case "orchestrator.task.failed":
            task_id = data.get("task_id", "")
            if task_id in state.tasks:
                state.tasks[task_id].status = "failed"

        case "supervisor.job.queued":
            job_id = data.get("job_id", "")
            task_id = data.get("task_id", "")
            if job_id:
                _ensure_job(
                    state,
                    job_id=job_id,
                    task_id=task_id,
                    role=data.get("role", ""),
                    bundle_url=state.tasks.get(task_id).bundle_url if task_id in state.tasks else "",
                    target_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                state.jobs[job_id]._seen_events.add("supervisor.job.queued")
                # Restore original wall-clock queue time from event payload so
                # wait_ms remains accurate across restarts.
                if "queued_at" in data:
                    state.jobs[job_id]._queued_at = data["queued_at"]

        case "supervisor.job.dequeued":
            job_id = data.get("job_id", "")
            if job_id and job_id in state.jobs:
                state.jobs[job_id]._seen_events.add("supervisor.job.dequeued")

        case "supervisor.job.launched":
            job_id = data.get("job_id", "")
            task_id = data.get("task_id", "")
            if job_id:
                job = _ensure_job(
                    state,
                    job_id=job_id,
                    task_id=task_id,
                    role=data.get("role", ""),
                    bundle_url=state.tasks.get(task_id).bundle_url if task_id in state.tasks else "",
                    target_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                job.status = "active"
                job.pod_id = data.get("pod_id") or None
                # Update task status to active
                if task_id in state.tasks:
                    state.tasks[task_id].status = "active"

        case "supervisor.job.failed":
            job_id = data.get("job_id", "")
            task_id = data.get("task_id", "")
            if job_id:
                _ensure_job(
                    state,
                    job_id=job_id,
                    task_id=task_id,
                    role=data.get("role", ""),
                    bundle_url=state.tasks.get(task_id).bundle_url if task_id in state.tasks else "",
                    target_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                state.jobs[job_id]._seen_events.add("supervisor.job.failed")
                _apply_terminal_synthesis(state, job_id)

        case "coordinator.job.completed":
            job_id = data.get("job_id", "")
            task_id = data.get("task_id", "")
            if job_id:
                _ensure_job(
                    state,
                    job_id=job_id,
                    task_id=task_id,
                    role=data.get("role", ""),
                    bundle_url=state.tasks.get(task_id).bundle_url if task_id in state.tasks else "",
                    target_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                state.jobs[job_id].bundle_sha = data.get("bundle_sha")
                state.jobs[job_id]._seen_events.add("coordinator.job.completed")
                _apply_terminal_synthesis(state, job_id)

        case "coordinator.job.failed":
            job_id = data.get("job_id", "")
            task_id = data.get("task_id", "")
            if job_id:
                _ensure_job(
                    state,
                    job_id=job_id,
                    task_id=task_id,
                    role=data.get("role", ""),
                    bundle_url=state.tasks.get(task_id).bundle_url if task_id in state.tasks else "",
                    target_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                state.jobs[job_id]._seen_events.add("coordinator.job.failed")
                _apply_terminal_synthesis(state, job_id)

        case "agent.job.completed":
            job_id = data.get("job_id", "")
            task_id = data.get("task_id", "")
            if job_id:
                _ensure_job(
                    state,
                    job_id=job_id,
                    task_id=task_id,
                    role=data.get("role", ""),
                    bundle_url=state.tasks.get(task_id).bundle_url if task_id in state.tasks else "",
                    target_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                state.jobs[job_id]._seen_events.add("agent.job.completed")
                _apply_terminal_synthesis(state, job_id)

        case "agent.job.failed":
            job_id = data.get("job_id", "")
            task_id = data.get("task_id", "")
            if job_id:
                _ensure_job(
                    state,
                    job_id=job_id,
                    task_id=task_id,
                    role=data.get("role", ""),
                    bundle_url=state.tasks.get(task_id).bundle_url if task_id in state.tasks else "",
                    target_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                state.jobs[job_id]._seen_events.add("agent.job.failed")
                _apply_terminal_synthesis(state, job_id)

        case _ if (
            event_type == "coordinator.analyzer.result"
        ):
            job_id = data.get("job_id", "")
            # Find bundle_url from job
            bundle_url = ""
            if job_id in state.jobs:
                bundle_url = state.jobs[job_id].bundle_url
            if bundle_url:
                state.bundle_observations[bundle_url] = (
                    state.bundle_observations.get(bundle_url, 0) + 1
                )

    if event_type in _JOB_ACTIVITY_EVENTS:
        task_id = data.get("task_id", "")
        if task_id and task_id in state.tasks:
            ts_str = event.get("ts")
            if ts_str:
                try:
                    ts_float = datetime.fromisoformat(ts_str).replace(tzinfo=timezone.utc).timestamp()
                except (ValueError, TypeError):
                    ts_float = time.time()
            else:
                ts_float = time.time()
            if ts_float > state.tasks[task_id].last_job_activity_ts:
                state.tasks[task_id].last_job_activity_ts = ts_float

    if event_id and event.get("ts"):
        state.cursor = f"{event.get('ts')}|{event_id}"
    return state


def _apply_terminal_synthesis(state: TrenniState, job_id: str) -> None:
    """Apply 3-layer terminal state synthesis to a job."""
    job = state.jobs.get(job_id)
    if job is None:
        return
    status, cause = synthesize_job_terminal(job._seen_events)
    if status != "indeterminate":
        job.status = status
        job.cause = cause
        # Propagate to task if all jobs for that task are terminal
        _check_task_completion(state, job.task_id)


def synthesize_job_terminal(seen_events: set[str]) -> tuple[str, str | None]:
    """3-layer terminal state synthesis.

    Returns (status, cause) where status ∈ {completed, failed, indeterminate}.
    """
    if "supervisor.job.failed" in seen_events:
        return "failed", "supervisor"
    if "coordinator.job.failed" in seen_events:
        return "failed", "finalize"
    if "agent.job.failed" in seen_events:
        return "failed", "agent"
    if "coordinator.job.completed" in seen_events and "agent.job.completed" in seen_events:
        return "completed", None
    return "indeterminate", None


def _check_task_completion(state: TrenniState, task_id: str) -> None:
    """Mark a Task completed/failed if all its jobs are in a terminal state."""
    task = state.tasks.get(task_id)
    if task is None or task.status in ("completed", "failed"):
        return
    if not task.jobs:
        return
    terminal_statuses = {
        state.jobs[jid].status
        for jid in task.jobs
        if jid in state.jobs
    }
    if not terminal_statuses:
        return
    non_terminal = terminal_statuses - {"completed", "failed", "rejected"}
    if non_terminal:
        return
    if "failed" in terminal_statuses:
        task.status = "failed"
    else:
        task.status = "completed"


def _ensure_task(
    state: TrenniState,
    *,
    task_id: str,
    goal: str,
    bundle_url: str,
) -> TaskState:
    task = state.tasks.get(task_id)
    if task is None:
        task = TaskState(task_id=task_id, goal=goal, bundle_url=bundle_url)
        state.tasks[task_id] = task
        return task

    if goal and not task.goal:
        task.goal = goal
    if bundle_url and not task.bundle_url:
        task.bundle_url = bundle_url
    return task


def _ensure_job(
    state: TrenniState,
    *,
    job_id: str,
    task_id: str,
    role: str,
    bundle_url: str,
    target_repo: str,
    goal: str,
) -> JobState:
    job = state.jobs.get(job_id)
    if job is None:
        job = add_job_to_state(
            state,
            job_id=job_id,
            task_id=task_id,
            role=role or "worker",
            bundle_url=bundle_url,
            target_repo=target_repo or bundle_url,
            goal=goal,
        )
        return job

    if task_id and not job.task_id:
        job.task_id = task_id
    if role and not job.role:
        job.role = role
    if bundle_url and not job.bundle_url:
        job.bundle_url = bundle_url
    if target_repo and not job.target_repo:
        job.target_repo = target_repo
    if goal and not job.goal:
        job.goal = goal
    if task_id:
        task = _ensure_task(
            state,
            task_id=task_id,
            goal=goal,
            bundle_url=bundle_url,
        )
        if job_id not in task.jobs:
            task.jobs.append(job_id)
    return job


def add_job_to_state(
    state: TrenniState,
    *,
    job_id: str,
    task_id: str,
    role: str,
    bundle_url: str,
    target_repo: str,
    goal: str,
    after: list[str] | None = None,
    condition: str = "immediate",
) -> JobState:
    """Create and register a new pending Job in state."""
    existing = state.jobs.get(job_id)
    if existing is not None:
        if task_id in state.tasks and job_id not in state.tasks[task_id].jobs:
            state.tasks[task_id].jobs.append(job_id)
        return existing

    job = JobState(
        job_id=job_id,
        task_id=task_id,
        role=role,
        bundle_url=bundle_url,
        target_repo=target_repo,
        goal=goal,
        after=after or [],
        condition=condition,
        _queued_at=time.time(),
    )
    state.jobs[job_id] = job
    if task_id in state.tasks and job_id not in state.tasks[task_id].jobs:
        state.tasks[task_id].jobs.append(job_id)
    return job
