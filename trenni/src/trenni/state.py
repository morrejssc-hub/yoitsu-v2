"""Pure-functional state machine for Trenni.

TrenniState is rebuilt from scratch by replaying all events (crash recovery).
apply(state, event) is the single reducer — it must be a pure function with
no side effects, callable during both live processing and full replay.
"""

from __future__ import annotations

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
    workspace_repo: str
    goal: str
    bundle_ref: str = ""
    pod_id: str | None = None
    status: Literal["pending", "active", "completed", "failed", "indeterminate", "waiting", "rejected"] = "pending"
    cause: str | None = None   # "supervisor" | "finalize" | "agent"
    bundle_sha: str | None = None
    pr_url: str = ""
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
    # Task-scoped environment ref copied onto jobs for Supervisor/Coordinator launch.
    # None for legacy tasks.
    task_env_ref: dict | None = None
    # Wall-clock timestamp when the job status was last changed (for exit-role ordering)
    _ts_changed: float = 0.0


@dataclass
class TaskState:
    task_id: str
    goal: str
    bundle_url: str
    bundle_ref: str = ""
    # Per §2.6: 'pending' is an active sub-state (not terminal).
    # - 'pending' as initial state: task created but not yet active
    # - 'pending' after exit job failed: task stopped scheduling but not finalized
    # Terminal states: 'completed', 'failed'
    status: Literal["pending", "active", "completed", "failed"] = "pending"
    jobs: list[str] = field(default_factory=list)
    observation_count: int = 0
    last_review_spawned_ts: float = 0.0
    last_job_activity_ts: float = 0.0
    # Bundle-declared exit role (e.g. "evaluator"); task terminal is determined by
    # this role's job reaching a terminal state, not by all-jobs conjunction (§2.3).
    default_exit_role: str = "evaluator"
    # Task environment fingerprint (factorio save, mods, version, scenario, etc.)
    # Set from orchestrator.task.created.data.task_env_ref; preserved across
    # checkpoint serialize/deserialize. None for legacy tasks.
    task_env_ref: dict | None = None


@dataclass
class TrenniState:
    tasks: dict[str, TaskState] = field(default_factory=dict)
    jobs: dict[str, JobState] = field(default_factory=dict)
    # Per-bundle observation accumulation (keyed by bundle_url)
    bundle_observations: dict[str, int] = field(default_factory=dict)
    bundle_last_review: dict[str, float] = field(default_factory=dict)
    cursor: str | None = None


@dataclass
class EvolutionAuditRecord:
    baseline_sha: str
    candidate_sha: str
    audit_tree_sha: str
    case_id: str
    audit_task_id: str
    audit_report_path: str
    outcome: str


@dataclass
class EvolutionState:
    accepted_baseline_sha: str | None = None
    latest_candidate_sha: str | None = None
    last_audit: EvolutionAuditRecord | None = None
    unreviewed_head_sha: str | None = None
    recommended_audit_candidate_sha: str | None = None

    def to_dict(self) -> dict:
        return {
            "accepted_baseline_sha": self.accepted_baseline_sha,
            "latest_candidate_sha": self.latest_candidate_sha,
            "last_audit": self.last_audit.__dict__ if self.last_audit else None,
            "unreviewed_head_sha": self.unreviewed_head_sha,
            "recommended_audit_candidate_sha": self.recommended_audit_candidate_sha,
        }


class EvolutionProjection:
    """Read-only projection for evolution audit facts."""

    _EVENT_TYPES = frozenset({
        "evolution.baseline.accepted",
        "evolution.candidate.produced",
        "evolution.audit.compared",
        "evolution.candidate.rejected",
    })

    def __init__(self) -> None:
        self._accepted_baseline_sha: str | None = None
        self._latest_candidate_sha: str | None = None
        self._produced_candidates: list[str] = []
        self._produced_seen: set[str] = set()
        self._covered: set[str] = set()
        self._last_audit: EvolutionAuditRecord | None = None

    def apply(self, event: dict) -> None:
        event_type = event.get("type", "")
        if event_type not in self._EVENT_TYPES:
            return
        data = event.get("data") or {}

        if event_type == "evolution.baseline.accepted":
            bundle_sha = _sha_or_none(data.get("bundle_sha"))
            if bundle_sha:
                self._accepted_baseline_sha = bundle_sha
                self._covered.add(bundle_sha)
            return

        if event_type == "evolution.candidate.produced":
            child_sha = _sha_or_none(data.get("child_sha"))
            if child_sha:
                self._latest_candidate_sha = child_sha
                if child_sha not in self._produced_seen:
                    self._produced_candidates.append(child_sha)
                    self._produced_seen.add(child_sha)
            return

        if event_type == "evolution.audit.compared":
            candidate_sha = _sha_or_none(data.get("candidate_sha"))
            baseline_sha = _sha_or_none(data.get("baseline_sha")) or ""
            if candidate_sha:
                self._covered.add(candidate_sha)
            self._last_audit = EvolutionAuditRecord(
                baseline_sha=baseline_sha,
                candidate_sha=candidate_sha or "",
                audit_tree_sha=str(data.get("audit_tree_sha") or ""),
                case_id=str(data.get("case_id") or ""),
                audit_task_id=str(data.get("audit_task_id") or ""),
                audit_report_path=str(data.get("audit_report_path") or ""),
                outcome=str(data.get("outcome") or ""),
            )
            return

        if event_type == "evolution.candidate.rejected":
            candidate_sha = _sha_or_none(data.get("candidate_sha"))
            if candidate_sha:
                self._covered.add(candidate_sha)

    def state(self) -> EvolutionState:
        recommended = next(
            (sha for sha in reversed(self._produced_candidates) if sha not in self._covered),
            None,
        )
        return EvolutionState(
            accepted_baseline_sha=self._accepted_baseline_sha,
            latest_candidate_sha=self._latest_candidate_sha,
            last_audit=self._last_audit,
            unreviewed_head_sha=recommended,
            recommended_audit_candidate_sha=recommended,
        )


def project_evolution(events: list[dict]) -> EvolutionState:
    projection = EvolutionProjection()
    for event in events:
        projection.apply(event)
    return projection.state()


def _sha_or_none(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    if len(value) == 40 and all(ch in "0123456789abcdef" for ch in value):
        return value
    return None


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


def counts_toward_observation(event: dict) -> bool:
    """Return whether an analyzer result should increment evolution observations."""
    if event.get("type") != "coordinator.analyzer.result":
        return False
    data = event.get("data") or {}
    return data.get("audit_run") is not True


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
            task_env_ref = data.get("task_env_ref")
            bundle_ref = data.get("bundle_ref") or data.get("bundle_sha") or ""
            if task_id and task_id not in state.tasks:
                state.tasks[task_id] = TaskState(
                    task_id=task_id,
                    goal=data.get("goal", ""),
                    bundle_url=data.get("bundle_url", ""),
                    bundle_ref=bundle_ref,
                    default_exit_role=data.get("default_exit_role") or data.get("role", "worker"),
                    task_env_ref=task_env_ref if isinstance(task_env_ref, dict) and task_env_ref else None,
                )

        case "orchestrator.task.created":
            task_id = data.get("task_id", "")
            task_env_ref = data.get("task_env_ref")
            bundle_ref = data.get("bundle_ref") or data.get("bundle_sha") or ""
            if task_id and task_id not in state.tasks:
                state.tasks[task_id] = TaskState(
                    task_id=task_id,
                    goal=data.get("goal", ""),
                    bundle_url=data.get("bundle", "") or data.get("bundle_url", ""),
                    bundle_ref=bundle_ref,
                    default_exit_role=data.get("default_exit_role", "worker"),
                    task_env_ref=task_env_ref if isinstance(task_env_ref, dict) and task_env_ref else None,
                )
            # P1-A: always update default_exit_role from event payload even if task already exists
            if task_id in state.tasks:
                exit_role = data.get("default_exit_role")
                if exit_role:
                    state.tasks[task_id].default_exit_role = exit_role
                if bundle_ref and not state.tasks[task_id].bundle_ref:
                    state.tasks[task_id].bundle_ref = bundle_ref
                # Update task_env_ref if provided (trigger override wins)
                if isinstance(task_env_ref, dict) and task_env_ref:
                    state.tasks[task_id].task_env_ref = task_env_ref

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
                    workspace_repo="",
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
                    workspace_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                job.status = "active"
                job.pod_id = data.get("pod_id") or None
                # P2-A: only set task active if not already in a terminal state
                if task_id in state.tasks:
                    if state.tasks[task_id].status not in ("completed", "failed"):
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
                    workspace_repo="",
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
                    workspace_repo="",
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
                    workspace_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                state.jobs[job_id]._seen_events.add("coordinator.job.failed")
                _apply_terminal_synthesis(state, job_id)

        case "coordinator.capability.completed":
            job_id = data.get("job_id", "")
            task_id = data.get("task_id", "")
            details = data.get("details") or {}
            pr_url = data.get("pr_url") or ""
            if isinstance(details, dict) and details.get("action") == "pr_opened":
                pr_url = pr_url or details.get("pr_url") or ""
            if job_id and data.get("name") == "git.pr_opened":
                job = _ensure_job(
                    state,
                    job_id=job_id,
                    task_id=task_id,
                    role=data.get("role", ""),
                    bundle_url=state.tasks.get(task_id).bundle_url if task_id in state.tasks else "",
                    workspace_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                job.pr_url = str(pr_url)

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
                    workspace_repo="",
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
                    workspace_repo="",
                    goal=state.tasks.get(task_id).goal if task_id in state.tasks else "",
                )
                state.jobs[job_id]._seen_events.add("agent.job.failed")
                _apply_terminal_synthesis(state, job_id)

        case _ if counts_toward_observation(event):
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
        job._ts_changed = time.time()
        task = state.tasks.get(job.task_id)
        if task is not None:
            _check_task_exit_role(state, job.task_id, task.default_exit_role)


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


def _check_task_exit_role(state: TrenniState, task_id: str, exit_role: str) -> tuple[str | None, str | None]:
    """Mark a Task completed/pending when the exit-role job reaches terminal.

    Per §2.3: task terminal is determined solely by the bundle-declared
    default_exit role's job, not by all-jobs conjunction.

    Per §2.6: exit job failed → task.status = 'pending' (not 'failed');
    exit job completed → task.status = 'completed'.

    Returns (exit_job_id, new_status) if the task transitioned to a terminal
    or pending state, or (None, None) if no transition occurred.
    """
    task = state.tasks.get(task_id)
    if task is None or task.status in ("completed", "failed"):
        return None, None
    exit_jobs = [state.jobs[jid] for jid in task.jobs if jid in state.jobs and state.jobs[jid].role == exit_role]
    # Exit-job-failed pending: already set by a prior failed exit job — skip re-processing.
    # Initial pending (no failed exit job yet) still needs to be processed.
    if task.status == "pending" and any(j.status == "failed" for j in exit_jobs):
        return None, None
    terminal_exit = [j for j in exit_jobs if j.status in ("completed", "failed")]
    if not terminal_exit:
        return None, None
    # Take the first exit job that reached terminal (earliest _ts_changed)
    earliest = min(terminal_exit, key=lambda j: j._ts_changed)
    exit_job_id = earliest.job_id
    # Per §2.6: exit job failed → pending (not failed); completed → completed
    if earliest.status == "completed":
        task.status = "completed"
        return exit_job_id, "completed"
    else:  # earliest.status == "failed"
        task.status = "pending"
        return exit_job_id, "pending"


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
    workspace_repo: str,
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
            workspace_repo=workspace_repo or bundle_url,
            goal=goal,
        )
        return job

    if task_id and not job.task_id:
        job.task_id = task_id
    if role and not job.role:
        job.role = role
    if bundle_url and not job.bundle_url:
        job.bundle_url = bundle_url
    if workspace_repo and not job.workspace_repo:
        job.workspace_repo = workspace_repo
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
        if task.bundle_ref and not job.bundle_ref:
            job.bundle_ref = task.bundle_ref
        if task.task_env_ref and not job.task_env_ref:
            job.task_env_ref = task.task_env_ref
    return job


def add_job_to_state(
    state: TrenniState,
    *,
    job_id: str,
    task_id: str,
    role: str,
    bundle_url: str,
    workspace_repo: str,
    goal: str,
    bundle_ref: str = "",
    after: list[str] | None = None,
    condition: str = "immediate",
    task_env_ref: dict | None = None,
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
        bundle_ref=bundle_ref or (
            state.tasks[task_id].bundle_ref if task_id in state.tasks else ""
        ),
        workspace_repo=workspace_repo,
        goal=goal,
        after=after or [],
        condition=condition,
        task_env_ref=task_env_ref or (
            state.tasks[task_id].task_env_ref if task_id in state.tasks else None
        ),
        _queued_at=time.time(),
    )
    state.jobs[job_id] = job
    if task_id in state.tasks and job_id not in state.tasks[task_id].jobs:
        state.tasks[task_id].jobs.append(job_id)
    return job
