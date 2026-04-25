"""Trenni task + job scheduling engine.

Owns task/job state and business logic. Has no knowledge of Pasloe — all
event I/O is done by ControlPlane, which calls into this layer and drains
the pending emissions queue after each operation.
"""

from __future__ import annotations

import dataclasses
import re
import time
import uuid
from typing import Any

from loguru import logger

from yoitsu_contracts.events import EventTypes, OrchestratorPrUpdatedData, event_data

from trenni.supervisor import Supervisor
from trenni.settings import TrenniSettings
from trenni.state import (
    JobState,
    TaskState,
    TrenniState,
    add_job_to_state,
    apply,
    counts_toward_observation,
)

_GITHUB_PR_URL_PATTERNS = (
    re.compile(r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pull/(?P<number>\d+)(?:/.*)?$"),
    re.compile(r"^https://api\.github\.com/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pulls/(?P<number>\d+)(?:/.*)?$"),
)
_BUNDLE_ENV_REF_SEP = "\x1f"


class Orchestrator:
    def __init__(self, settings: TrenniSettings, supervisor: Supervisor) -> None:
        self._settings = settings
        self._jobs = supervisor
        self.state = TrenniState()
        # task IDs for which orchestrator.task.created has been emitted
        self._emitted_task_events: set[str] = set()
        # task IDs for which orchestrator.task.completed/failed has been emitted
        self._emitted_task_terminals: set[str] = set()
        # task IDs for which orchestrator.task.pending has been emitted
        self._emitted_task_pending: set[str] = set()
        # job_id → (monotonic exit time, coordinator exit code)
        self._pod_exit_times: dict[str, tuple[float, int]] = {}
        # bundle_url or bundle_url@bundle_sha → BundleObservation config cache
        self._bundle_observation_config: dict[str, dict] = {}
        # Events queued for ControlPlane to emit to Pasloe
        self._pending_emissions: list[tuple[str, dict]] = []
        # Set to True during replay to suppress all Pasloe emissions
        self._suppress_emit: bool = False
        # task IDs for which stall recovery has already been triggered this session
        self._stall_recovered: set[str] = set()
        # Monotonically increasing count of events processed (live + replay)
        self._events_seen: int = 0
        # job_id → spec dict for jobs waiting on condition/after dependencies.
        # Each value: {"role", "sub_goal", "after", "condition", "task_id", "goal",
        #              "bundle_url", "workspace_repo"}
        self._pending_job_specs: dict[str, dict] = {}
        # PR URL → owning job_id for ingress webhook routing.
        self._pr_url_index: dict[str, str] = {}
        # bundle_url or bundle_url@bundle_ref → pre-loaded task_environment dict from bundle.yaml.
        # Populated externally (e.g. by ControlPlane or coordinator bundle loader)
        # before triggers are processed.
        self._bundle_env_overrides: dict[str, dict] = {}
        # bundle_url or bundle_url@bundle_ref → bundle scheduling config.
        self._bundle_scheduling_config: dict[str, dict] = {}
        # bundle_urls whose task_environment has not yet been loaded.
        # _handle_trigger adds here on first sighting (live only).
        # ControlPlane drains it by fetching bundle.yaml and calling
        # register_bundle_env(). Not serialized — repopulated on next trigger.
        self._pending_bundle_envs: set[str] = set()

    def configure_pasloe_push_keys(self, keys: dict[str, str]) -> None:
        """Pass Pasloe source credentials to the runtime owner."""
        if hasattr(self._jobs, "configure_pasloe_push_keys"):
            self._jobs.configure_pasloe_push_keys(keys)

    # ------------------------------------------------------------------
    # Emission interface — ControlPlane drains this after each call
    # ------------------------------------------------------------------

    def _emit(self, event_type: str, data: dict) -> None:
        if not self._suppress_emit:
            self._pending_emissions.append((event_type, data))

    def drain_emissions(self) -> list[tuple[str, dict]]:
        out = self._pending_emissions[:]
        self._pending_emissions.clear()
        return out

    def _requeue_emissions(self, emissions: list[tuple[str, dict]]) -> None:
        """Prepend unsent emissions back to the queue (called by ControlPlane on failure)."""
        self._pending_emissions[:0] = emissions

    # ------------------------------------------------------------------
    # Replay — called by ControlPlane during state rebuild (no side effects)
    # ------------------------------------------------------------------

    def replay(self, events: list[dict]) -> None:
        """Apply historical events to rebuild state. Suppresses all emissions."""
        self._suppress_emit = True
        try:
            for event in events:
                apply(self.state, event)
                self._events_seen += 1
                etype = event.get("type", "")
                if etype == "orchestrator.task.created":
                    tid = (event.get("data") or {}).get("task_id", "")
                    if tid:
                        self._emitted_task_events.add(tid)
                elif etype in ("orchestrator.task.completed", "orchestrator.task.failed"):
                    tid = (event.get("data") or {}).get("task_id", "")
                    if tid:
                        self._emitted_task_terminals.add(tid)
                elif etype == "orchestrator.task.pending":
                    tid = (event.get("data") or {}).get("task_id", "")
                    if tid:
                        self._emitted_task_pending.add(tid)
                self._dispatch(event, replay=True)
        finally:
            self._suppress_emit = False

    # ------------------------------------------------------------------
    # Live processing — called by ControlPlane each tick
    # ------------------------------------------------------------------

    def process_events(self, events: list[dict]) -> None:
        """Apply new events and dispatch side effects."""
        for event in events:
            apply(self.state, event)
            self._dispatch(event, replay=False)
            self._events_seen += 1

    # ------------------------------------------------------------------
    # Job scheduling — called by ControlPlane each tick
    # ------------------------------------------------------------------

    def launch_ready_jobs(self) -> None:
        """Launch all pending jobs whose dependencies are met. Emits queued/dequeued/launched."""
        for job in list(self.state.jobs.values()):
            if job.status != "pending":
                continue
            task = self.state.tasks.get(job.task_id)
            if task and task.status in ("completed", "failed"):
                continue
            # Per §2.6: pending is an active sub-state with two cases:
            # - Initial pending (task created, no active job yet): allow launch
            # - Exit-job-failed pending: stop scheduling (exit role job failed)
            if task and task.status == "pending":
                # Check if this is exit-job-failed pending (has a failed exit role job)
                exit_role = task.default_exit_role
                has_failed_exit = any(
                    self.state.jobs.get(jid)
                    and self.state.jobs[jid].role == exit_role
                    and self.state.jobs[jid].status == "failed"
                    for jid in task.jobs
                )
                if has_failed_exit:
                    continue  # Exit-job-failed pending: stop scheduling
            if not self._dependencies_met(job):
                # Emit dequeued(requeue) every tick so operators can observe stuck jobs.
                # With _queued_at set, wait_ms grows monotonically and shows real latency.
                self._emit("supervisor.job.dequeued", {
                    "job_id": job.job_id,
                    "reason": "requeue",
                    "wait_ms": int((time.time() - job._queued_at) * 1000) if job._queued_at else 0,
                    "detail": f"unmet after dependencies: {job.after}",
                })
                continue
            max_concurrent = self._max_concurrent_jobs_for_bundle(job.bundle_url, job.bundle_ref)
            if (
                max_concurrent is not None
                and self._active_jobs_for_bundle(job.bundle_url, job.bundle_ref) >= max_concurrent
            ):
                self._emit("supervisor.job.dequeued", {
                    "job_id": job.job_id,
                    "reason": "requeue",
                    "wait_ms": int((time.time() - job._queued_at) * 1000) if job._queued_at else 0,
                    "detail": f"bundle concurrency limit reached: {max_concurrent}",
                })
                continue
            self._launch_job(job)

    def _dependencies_met(self, job: JobState) -> bool:
        """Check if all after dependencies for a job are in terminal states."""
        if not job.after:
            return True
        for dep_id in job.after:
            dep = self.state.jobs.get(dep_id)
            if dep is None:
                # Dependency doesn't exist — treat as met (avoid deadlock)
                logger.warning(
                    f"Job {job.job_id[:8]}: dependency {dep_id[:8]} not found; proceeding"
                )
                continue
            if dep.status not in ("completed", "failed"):
                return False
        return True

    # ------------------------------------------------------------------
    # Backfill — called by ControlPlane; Pasloe queries stay in ControlPlane
    # ------------------------------------------------------------------

    def pending_backfill_jobs(self, now: float, window: float) -> list[tuple[str, str, int]]:
        """Return (job_id, pod_id, exit_code) for jobs past the backfill window."""
        result = []
        for job_id, (exit_time, exit_code) in list(self._pod_exit_times.items()):
            if now - exit_time >= window:
                job = self.state.jobs.get(job_id)
                pod_id = job.pod_id if job else ""
                result.append((job_id, pod_id, exit_code))
        return result

    def handle_backfill_result(
        self, job_id: str, event_types: set[str], exit_code: int
    ) -> None:
        """Process a completed backfill window for one job.

        ControlPlane queries Pasloe for job events and passes the type-set here.
        Queues any supervisor events for emission and destroys the pod.
        """
        job = self.state.jobs.get(job_id)
        if job is None:
            self._pod_exit_times.pop(job_id, None)
            return

        has_runtime_completed = "coordinator.job.completed" in event_types
        has_any_terminal = bool(
            event_types & {"coordinator.job.completed", "coordinator.job.failed", "agent.job.failed"}
        )

        if has_runtime_completed and exit_code != 0:
            self._emit("supervisor.job.crashed", {
                "job_id": job_id,
                "pod_id": job.pod_id or "",
                "exit_code": exit_code,
            })
            logger.warning(
                f"Job {job_id[:8]}: coordinator exited with code {exit_code} "
                "after coordinator.job.completed (post-success phase) — not "
                "changing terminal state"
            )
        elif has_runtime_completed:
            logger.info(
                f"Job {job_id[:8]}: coordinator exited cleanly after coordinator.job.completed"
            )
        elif not has_any_terminal:
            self._emit("supervisor.job.failed", {
                "job_id": job_id,
                "pod_id": job.pod_id or "",
                "reason": f"pod_exited_without_terminal_event:exit_code={exit_code}",
            })
            logger.error(
                f"Job {job_id[:8]}: pod exited with code {exit_code} without "
                "terminal event → supervisor.job.failed"
            )

        if job.pod_id:
            try:
                self._jobs.destroy_job(job.pod_id)
            except Exception as exc:
                logger.warning(f"Failed to destroy pod {job.pod_id}: {exc}")

        self._pod_exit_times.pop(job_id, None)

    # ------------------------------------------------------------------
    # Task creation recovery — called by ControlPlane after rebuild_state
    # ------------------------------------------------------------------

    def emit_pending_task_creations(self) -> None:
        """Re-emit orchestrator.task.created for tasks missing from the event log.

        This closes the crash window where Trenni consumed a trigger but crashed
        before _drain() persisted the queued task.created to Pasloe. During
        replay, _suppress_emit prevents _handle_trigger from adding the task_id
        to _emitted_task_events, so any task built from an unconfirmed trigger
        will have its event re-emitted here with trigger='recovery'.
        """
        for task_id, task in self.state.tasks.items():
            if task_id in self._emitted_task_events:
                continue
            self._emit("orchestrator.task.created", {
                "task_id": task_id,
                "goal": task.goal,
                "bundle": task.bundle_url,
                "trigger": "recovery",
                "default_exit_role": task.default_exit_role,
                **({"task_env_ref": task.task_env_ref} if task.task_env_ref else {}),
            })
            self._emitted_task_events.add(task_id)
            logger.info(f"Recovered missing task.created for task {task_id[:8]}")

    # ------------------------------------------------------------------
    # Task terminals — called by ControlPlane each tick
    # ------------------------------------------------------------------

    def emit_pending_task_terminals(self) -> None:
        """Queue orchestrator.task.completed/failed for newly terminal tasks."""
        for task_id, task in self.state.tasks.items():
            if task.status not in ("completed", "failed"):
                continue
            if task_id in self._emitted_task_terminals:
                continue
            # Find the exit job that determined the terminal state
            exit_job_id = self._find_exit_job_id(task)
            event_type = f"orchestrator.task.{task.status}"
            self._emit(event_type, {
                "task_id": task_id,
                "goal": task.goal,
                "bundle": task.bundle_url,
                "exit_job_id": exit_job_id,
            })
            self._emitted_task_terminals.add(task_id)
            self._stall_recovered.discard(task_id)
            logger.info(f"Task {task_id[:8]} → {event_type}")

    def emit_pending_task_pending(self) -> None:
        """Queue orchestrator.task.pending for tasks newly in pending state (exit job failed).

        Per §2.6: when an exit role job fails, the task enters 'pending' state
        (an active sub-state, not terminal). This method emits the corresponding
        event so external systems can observe and intervene.
        """
        for task_id, task in self.state.tasks.items():
            if task.status != "pending":
                continue
            if task_id in self._emitted_task_pending:
                continue
            # Only emit if a failed exit job actually exists (not initial pending)
            exit_job_id = self._find_exit_job_id(task, status_filter="failed")
            if exit_job_id is None:
                continue
            self._emit("orchestrator.task.pending", {
                "task_id": task_id,
                "exit_job_id": exit_job_id,
                "reason": "exit_failed",
            })
            self._emitted_task_pending.add(task_id)
            self._stall_recovered.discard(task_id)
            logger.info(f"Task {task_id[:8]} → orchestrator.task.pending (exit_job={exit_job_id})")

    # ------------------------------------------------------------------
    # State serialization — called by ControlPlane for checkpoint writes
    # ------------------------------------------------------------------

    def serialize_state(self) -> dict:
        """Serialize all in-memory state to a JSON-safe dict."""
        def _job_to_dict(j: JobState) -> dict:
            d = dataclasses.asdict(j)
            d["_seen_events"] = list(j._seen_events)
            return d

        def _task_to_dict(t: TaskState) -> dict:
            return dataclasses.asdict(t)

        return {
            "tasks": {k: _task_to_dict(v) for k, v in self.state.tasks.items()},
            "jobs": {k: _job_to_dict(v) for k, v in self.state.jobs.items()},
            "bundle_observations": dict(self.state.bundle_observations),
            "bundle_last_review": dict(self.state.bundle_last_review),
            "cursor": self.state.cursor,
            "emitted_task_events": list(self._emitted_task_events),
            "emitted_task_terminals": list(self._emitted_task_terminals),
            "emitted_task_pending": list(self._emitted_task_pending),
            "bundle_observation_config": dict(self._bundle_observation_config),
            "pod_exit_times": {
                k: list(v) for k, v in self._pod_exit_times.items()
            },
            "pending_job_specs": dict(self._pending_job_specs),
            "pr_url_index": dict(self._pr_url_index),
            "bundle_env_overrides": dict(self._bundle_env_overrides),
            "bundle_scheduling_config": dict(self._bundle_scheduling_config),
            "events_seen": self._events_seen,
        }

    def deserialize_state(self, data: dict) -> None:
        """Restore state from a serialized dict (produced by serialize_state)."""
        state = TrenniState()
        for task_id, td in (data.get("tasks") or {}).items():
            state.tasks[task_id] = TaskState(**td)
        for job_id, jd in (data.get("jobs") or {}).items():
            seen = set(jd.pop("_seen_events", []))
            job = JobState(**jd)
            job._seen_events = seen
            state.jobs[job_id] = job
        state.bundle_observations = dict(data.get("bundle_observations") or {})
        state.bundle_last_review = dict(data.get("bundle_last_review") or {})
        state.cursor = data.get("cursor")
        self.state = state
        self._emitted_task_events = set(data.get("emitted_task_events") or [])
        self._emitted_task_terminals = set(data.get("emitted_task_terminals") or [])
        self._emitted_task_pending = set(data.get("emitted_task_pending") or [])
        self._bundle_observation_config = dict(data.get("bundle_observation_config") or {})
        self._pod_exit_times = {
            k: tuple(v) for k, v in (data.get("pod_exit_times") or {}).items()
        }
        self._pending_job_specs = dict(data.get("pending_job_specs") or {})
        self._pr_url_index = dict(data.get("pr_url_index") or {})
        if not self._pr_url_index:
            self._rebuild_pr_url_index()
        self._bundle_env_overrides = dict(data.get("bundle_env_overrides") or {})
        self._bundle_scheduling_config = dict(data.get("bundle_scheduling_config") or {})
        self._stall_recovered = set()
        self._events_seen = int(data.get("events_seen") or 0)

    # ------------------------------------------------------------------
    # Watchdog — stall detection, called by ControlPlane periodic hook
    # ------------------------------------------------------------------

    def scan_stalled_tasks(self, now: float, timeout: float) -> list[str]:
        """Return task_ids that are active, have no in-flight jobs, and have
        been idle longer than timeout seconds."""
        stalled = []
        for task_id, task in self.state.tasks.items():
            if task.status != "active":
                continue
            if task_id in self._stall_recovered:
                continue
            in_flight = any(
                j.task_id == task_id and j.status in ("pending", "active")
                for j in self.state.jobs.values()
            )
            if in_flight:
                continue
            if task.last_job_activity_ts == 0.0:
                continue
            if now - task.last_job_activity_ts > timeout:
                stalled.append(task_id)
        return stalled

    def recover_stalled_task(self, task_id: str) -> None:
        """Emit stall recovery signal. If bundle declares default_exit role,
        inject a job for it; otherwise emit diagnostic_only."""
        task = self.state.tasks.get(task_id)
        if task is None:
            return
        elapsed = time.time() - task.last_job_activity_ts
        default_exit_role = task.default_exit_role or None
        if default_exit_role:
            action = "exit_injected"
            self._inject_exit_role_job(task_id, task, default_exit_role)
        else:
            action = "diagnostic_only"
        self._emit("orchestrator.task.stall_recovered", {
            "task_id": task_id,
            "reason": "no_active_jobs",
            "elapsed": round(elapsed, 1),
            "action": action,
        })
        self._stall_recovered.add(task_id)
        logger.warning(
            f"Stall recovery: task={task_id[:8]} elapsed={elapsed:.0f}s action={action}"
        )

    def _find_exit_job_id(self, task: TaskState, status_filter: str | None = None) -> str | None:
        """Return the exit-role job_id that determined the task's terminal/pending state.

        Args:
            task: The task to examine.
            status_filter: If provided, only consider jobs with this status.
                          For pending tasks, use 'failed' to find the failed exit job.
                          For terminal tasks, None means consider both completed/failed.
        """
        exit_role = task.default_exit_role
        terminal = []
        allowed_statuses = (status_filter, ) if status_filter else ("completed", "failed")
        for jid in task.jobs:
            job = self.state.jobs.get(jid)
            if job is not None and job.role == exit_role and job.status in allowed_statuses:
                terminal.append(job)
        if not terminal:
            return None
        return min(terminal, key=lambda j: j._ts_changed).job_id

    def _inject_exit_role_job(self, task_id: str, task: TaskState, role: str) -> None:
        """Add a default_exit role job for a stalled task (pending → launched by next tick)."""
        job_id = self._stable_id("exit_role", task_id, role)
        add_job_to_state(
            self.state,
            job_id=job_id,
            task_id=task_id,
            role=role,
            bundle_url=task.bundle_url,
            bundle_ref=task.bundle_ref,
            workspace_repo=task.bundle_url,
            goal=task.goal,
            task_env_ref=task.task_env_ref,
        )

    # ------------------------------------------------------------------
    # Pod exit callback — Supervisor background thread calls this
    # ------------------------------------------------------------------

    def _on_pod_exit(self, pod_id: str, job_id: str, exit_code: int) -> None:
        logger.info(f"Pod {pod_id} exited (job={job_id[:8]}, code={exit_code})")
        self._pod_exit_times[job_id] = (time.monotonic(), exit_code)

    # ------------------------------------------------------------------
    # Internal dispatch
    # ------------------------------------------------------------------

    def _dispatch(self, event: dict, *, replay: bool) -> None:
        event_type: str = event.get("type", "")

        if event_type in (EventTypes.TRIGGER_MANUAL_RECEIVED, EventTypes.TRIGGER_EXTERNAL_RECEIVED):
            self._handle_trigger(event)

        elif event_type == EventTypes.INGRESS_GITHUB_RECEIVED:
            self._handle_pr_event(event, replay=replay)

        elif event_type == "agent.job.requested":
            self._handle_job_requested(event)

        elif event_type == "coordinator.capability.completed":
            self._remember_pr_url(event)

        elif not replay and counts_toward_observation(event):
            data: dict = event.get("data") or {}
            self._check_observation_threshold(data)

        # On terminal job events, check whether any waiting specs can be released
        if event_type in (
            "coordinator.job.completed",
            "coordinator.job.failed",
            "agent.job.completed",
            "agent.job.failed",
            "supervisor.job.failed",
        ):
            job_id = (event.get("data") or {}).get("job_id", "")
            self._check_waiting_specs(job_id or None)

    def _rebuild_pr_url_index(self) -> None:
        self._pr_url_index = {
            self._normalize_pr_url(job.pr_url): job.job_id
            for job in self.state.jobs.values()
            if self._normalize_pr_url(job.pr_url)
        }

    def _remember_pr_url(self, event: dict) -> None:
        data, _ = self._event_payload(event)
        if data.get("name") != "git.pr_opened":
            return
        job_id = str(data.get("job_id") or "")
        job = self.state.jobs.get(job_id)
        if job:
            pr_url = self._normalize_pr_url(job.pr_url)
            if pr_url:
                self._pr_url_index[pr_url] = job_id

    def _normalize_pr_url(self, pr_url: str) -> str:
        pr_url = pr_url.strip()
        for pattern in _GITHUB_PR_URL_PATTERNS:
            match = pattern.match(pr_url)
            if match:
                return (
                    f"https://github.com/{match.group('owner')}/"
                    f"{match.group('repo')}/pull/{match.group('number')}"
                )
        return pr_url

    def _handle_pr_event(self, event: dict, *, replay: bool) -> None:
        data, _ = self._event_payload(event)
        pr_url = self._normalize_pr_url(str(data.get("pr_url") or ""))
        if not pr_url:
            if not replay:
                logger.info("Ignoring PR webhook without pr_url")
            return

        job_id = self._pr_url_index.get(pr_url, "")
        if not job_id:
            if not replay:
                logger.info("Ignoring PR webhook without matching job", pr_url=pr_url)
            return

        job = self.state.jobs.get(job_id)
        if job is None:
            if not replay:
                logger.info("Ignoring PR webhook for unknown job", job_id=job_id, pr_url=pr_url)
            return

        kind = str(data.get("kind") or "")
        task = self.state.tasks.get(job.task_id)
        if kind == "pr_merged" and task is not None and task.status not in ("completed", "failed"):
            task.status = "completed"

        if replay:
            return

        self._emit(EventTypes.ORCHESTRATOR_PR_UPDATED, event_data(OrchestratorPrUpdatedData(
            job_id=job_id,
            pr_url=pr_url,
            kind=kind,
            head_sha=str(data.get("head_sha") or ""),
            failure_excerpt=data.get("failure_excerpt"),
        )))

        logger.info("Processed PR webhook", job_id=job_id, pr_url=pr_url, kind=kind)

    def _handle_trigger(self, event: dict) -> None:
        """Create Task + root Job for a trigger event (idempotent)."""
        data, event_id = self._event_payload(event)
        task_id = data.get("task_id") or ""
        if not task_id:
            task_id = self._stable_id("task", "trigger", event_id, data.get("goal", ""))
        bundle_url = data.get("bundle_url", "")
        bundle_ref = data.get("bundle_ref") or data.get("bundle_sha") or ""
        workspace_repo = data.get("workspace_repo") or bundle_url
        goal = data.get("goal", "")
        role = data.get("role", "worker")
        # Prefer trigger-supplied exit role; otherwise use the trigger role. Bundle
        # defaults must be supplied by the triggering event, not fetched from a live
        # branch, so replay remains event-sourced.
        default_exit_role = (
            data.get("default_exit_role")
            or role
        )

        # Signal ControlPlane to load bundle.yaml task_environment on first sighting.
        # Only during live processing (not replay) to keep replay deterministic.
        # The current trigger won't have bundle defaults yet (first miss), but
        # subsequent triggers for the same bundle_url will after ControlPlane drains.
        bundle_env_key = self._bundle_env_key(bundle_url, bundle_ref)
        if bundle_url and bundle_env_key not in self._bundle_env_overrides and not self._suppress_emit:
            self._pending_bundle_envs.add(bundle_env_key)

        # Synthesize task_env_ref: trigger.task_env (highest priority) wins over
        # bundle-declared task_environment (loaded via _bundle_env_overrides).
        trigger_env = data.get("task_env")
        bundle_env = self._bundle_env_overrides.get(bundle_env_key)
        task_env_ref = self._merge_task_env(bundle_env, trigger_env)

        if task_id not in self._emitted_task_events:
            # Ensure task exists (apply() creates it in normal flow;
            # direct calls / tests may skip apply)
            if task_id not in self.state.tasks:
                self.state.tasks[task_id] = TaskState(
                    task_id=task_id, goal=goal, bundle_url=bundle_url,
                    bundle_ref=bundle_ref,
                    default_exit_role=default_exit_role,
                    task_env_ref=task_env_ref if task_env_ref else None,
                )
            task = self.state.tasks[task_id]
            if bundle_ref and not task.bundle_ref:
                task.bundle_ref = bundle_ref
            # apply() creates task with task_env_ref=None; synthesize from
            # bundle + trigger now so the emitted event and task state agree.
            if task_env_ref and not task.task_env_ref:
                task.task_env_ref = task_env_ref
            emit_data: dict = {
                "task_id": task_id,
                "goal": goal,
                "bundle": bundle_url,
                "trigger": "manual",
                "default_exit_role": task.default_exit_role,
            }
            if bundle_ref:
                emit_data["bundle_ref"] = bundle_ref
            if task_env_ref:
                emit_data["task_env_ref"] = task_env_ref
            self._emit("orchestrator.task.created", emit_data)
            if not self._suppress_emit:
                self._emitted_task_events.add(task_id)

        if self.state.tasks[task_id].jobs:
            return

        job_id = self._stable_id("job", "root", task_id, role)
        add_job_to_state(
            self.state,
            job_id=job_id,
            task_id=task_id,
            role=role,
            bundle_url=bundle_url,
            bundle_ref=bundle_ref,
            workspace_repo=workspace_repo,
            goal=goal,
            task_env_ref=self.state.tasks[task_id].task_env_ref,
        )
        logger.info(f"Created Job {job_id[:8]} for Task {task_id[:8]} role={role!r}")

    def _handle_job_requested(self, event: dict) -> None:
        """Create sibling Jobs under the same parent task (agent.job.requested).

        Supports the new jobs-list format and backward-compatible single-job
        format (role/sub_goal at the top level without a 'jobs' key).
        """
        data, event_id = self._event_payload(event)
        parent_job_id = data.get("job_id", "")
        parent_job = self.state.jobs.get(parent_job_id)

        # ── Parse jobs list with backward compatibility ──
        raw_jobs = data.get("jobs")
        if raw_jobs is None:
            # Legacy single-job format: {role, sub_goal, ...} without 'jobs' key
            if "role" in data:
                raw_jobs = [{
                    "role": data["role"],
                    "sub_goal": data.get("sub_goal", ""),
                    "after": data.get("after", []),
                    "condition": data.get("condition", "immediate"),
                }]
            else:
                raw_jobs = []

        if not parent_job:
            logger.warning(f"Parent job {parent_job_id[:8]} not found for job.requested")
            return

        task_id = parent_job.task_id
        bundle_url = parent_job.bundle_url
        bundle_ref = parent_job.bundle_ref
        workspace_repo = parent_job.workspace_repo
        task_env_ref = parent_job.task_env_ref

        # First pass: compute all job_ids in this batch so we can resolve 'after' refs.
        # event_id is included in the seed so a second agent.job.requested from the same
        # task with the same role layout produces distinct job ids (no silent collision).
        batch_ids_by_role: dict[str, list[str]] = {}
        batch_job_ids: list[str] = []
        for index, job_spec in enumerate(raw_jobs):
            role = job_spec.get("role", "worker")
            job_id = self._stable_id("job", "sibling", task_id, event_id, role, str(index))
            batch_job_ids.append(job_id)
            batch_ids_by_role.setdefault(role, []).append(job_id)

        # Second pass: create or defer jobs
        for index, job_spec in enumerate(raw_jobs):
            role = job_spec.get("role", "worker")
            sub_goal = job_spec.get("sub_goal", "")
            goal = sub_goal or parent_job.goal
            condition = job_spec.get("condition", "immediate")
            job_id = self._stable_id("job", "sibling", task_id, event_id, role, str(index))

            # Resolve 'after' references: roles → job_ids within this batch
            raw_after = job_spec.get("after") or []
            resolved_after: list[str] = []
            for ref in raw_after:
                if ref in batch_ids_by_role:
                    # Role reference → all jobs with that role
                    resolved_after.extend(batch_ids_by_role[ref])
                elif ref in self.state.jobs:
                    # Direct job_id reference
                    resolved_after.append(ref)
                else:
                    logger.warning(
                        f"Job {job_id[:8]}: 'after' reference {ref!r} not found in batch"
                    )

            # condition=immediate with no after → queue directly
            if condition == "immediate" and not resolved_after:
                existing = self.state.jobs.get(job_id)
                add_job_to_state(
                    self.state,
                    job_id=job_id,
                    task_id=task_id,
                    role=role,
                    bundle_url=bundle_url,
                    bundle_ref=bundle_ref,
                    workspace_repo=workspace_repo,
                    goal=goal,
                    after=resolved_after,
                    condition=condition,
                    task_env_ref=task_env_ref,
                )
                if existing is None:
                    self._emit("supervisor.job.queued", {
                        "job_id": job_id,
                        "task_id": task_id,
                        "role": role,
                        "queued_at": self.state.jobs[job_id]._queued_at,
                    })
                    self.state.jobs[job_id]._seen_events.add("supervisor.job.queued")
                logger.info(
                    f"Spawned sibling Job {job_id[:8]} task={task_id[:8]} role={role!r} "
                    f"from {parent_job_id[:8]} after={resolved_after} condition={condition}"
                )
            else:
                # Store in pending waiting set; job will be created when condition is met
                self._pending_job_specs[job_id] = {
                    "role": role,
                    "sub_goal": sub_goal,
                    "after": resolved_after,
                    "condition": condition,
                    "task_id": task_id,
                    "goal": goal,
                    "bundle_url": bundle_url,
                    "bundle_ref": bundle_ref,
                    "workspace_repo": workspace_repo,
                    "task_env_ref": task_env_ref,
                }
                # Create the JobState in "waiting" status so the task sees it
                existing = self.state.jobs.get(job_id)
                if existing is None:
                    job = add_job_to_state(
                        self.state,
                        job_id=job_id,
                        task_id=task_id,
                        role=role,
                        bundle_url=bundle_url,
                        bundle_ref=bundle_ref,
                        workspace_repo=workspace_repo,
                        goal=goal,
                        after=resolved_after,
                        condition=condition,
                        task_env_ref=task_env_ref,
                    )
                    job.status = "waiting"
                logger.info(
                    f"Deferred Job {job_id[:8]} task={task_id[:8]} role={role!r} "
                    f"from {parent_job_id[:8]} after={resolved_after} condition={condition}"
                )
                # P1-A: immediately check if deps are already satisfied (replay or
                # planner spawns after workers already finished/failed).
                self._check_waiting_specs(None)

    # ------------------------------------------------------------------
    # Pending job specs — release when after-deps satisfy condition
    # ------------------------------------------------------------------

    def _check_waiting_specs(self, completed_job_id: str | None = None) -> None:
        """Scan waiting job specs and release those whose after-deps now satisfy
        their condition. Called after every terminal job event.

        If *completed_job_id* is None, performs a full scan of all waiting specs
        (used for initial check when a spec is first stored)."""
        released: list[str] = []
        rejected: list[str] = []

        for job_id, spec in list(self._pending_job_specs.items()):
            if job_id in released or job_id in rejected:
                continue
            condition: str = spec["condition"]
            after_ids: list[str] = spec["after"]

            if not after_ids:
                # No dependencies — should have been queued immediately,
                # but guard against edge cases.
                released.append(job_id)
                continue

            dep_statuses: list[str] = []
            all_exist = True
            for dep_id in after_ids:
                dep = self.state.jobs.get(dep_id)
                if dep is None:
                    all_exist = False
                    break
                dep_statuses.append(dep.status)

            if not all_exist:
                continue

            # All deps are in state — evaluate condition
            if condition == "immediate":
                # Immediate means release as soon as deps are terminal
                if all(s in ("completed", "failed", "rejected") for s in dep_statuses):
                    released.append(job_id)
            elif condition == "all_completed":
                if all(s == "completed" for s in dep_statuses):
                    released.append(job_id)
                elif any(s in ("failed", "rejected") for s in dep_statuses):
                    # Impossible: a failed/rejected dep means all_completed can never be true
                    rejected.append(job_id)
            elif condition == "all_terminal":
                if all(s in ("completed", "failed", "rejected") for s in dep_statuses):
                    released.append(job_id)
            elif condition == "any_failed":
                if any(s == "failed" for s in dep_statuses):
                    released.append(job_id)
                elif all(s in ("completed", "rejected") for s in dep_statuses):
                    # Impossible: all deps completed or rejected with no failures
                    rejected.append(job_id)

        for job_id in released:
            self._release_pending_spec(job_id)
        for job_id in rejected:
            self._reject_pending_spec(job_id)

    def _release_pending_spec(self, job_id: str) -> None:
        """Move a waiting job spec into the Supervisor queue."""
        spec = self._pending_job_specs.pop(job_id, None)
        if spec is None:
            return

        job = self.state.jobs.get(job_id)
        if job is None:
            # Should not happen — we create the JobState when deferring
            logger.warning(f"Pending spec {job_id[:8]} has no JobState; skipping")
            return

        # Transition from waiting → pending and emit queued.
        # Clear job.after: the condition has already been evaluated at release
        # time, so _dependencies_met in launch_ready_jobs must not re-block it
        # (fixes P1-B: any_failed jobs would otherwise wait for ALL deps).
        job.after = []
        # P2: reset _queued_at so wait_ms reflects only time in the ready queue,
        # not the entire waiting-for-dependencies period.
        job._queued_at = time.time()
        job.status = "pending"
        self._emit("supervisor.job.queued", {
            "job_id": job_id,
            "task_id": spec["task_id"],
            "role": spec["role"],
            "queued_at": job._queued_at,
        })
        if not self._suppress_emit:
            job._seen_events.add("supervisor.job.queued")
        logger.info(
            f"Released waiting Job {job_id[:8]} role={spec['role']!r} "
            f"condition={spec['condition']} after={spec['after']}"
        )

    def _reject_pending_spec(self, job_id: str) -> None:
        """Reject a waiting spec whose condition can never be satisfied.

        Sets job status to 'rejected' and removes from pending set."""
        spec = self._pending_job_specs.pop(job_id, None)
        if spec is None:
            return

        job = self.state.jobs.get(job_id)
        if job is not None:
            job.status = "rejected"
        logger.info(
            f"Rejected waiting Job {job_id[:8]} role={spec['role']!r} "
            f"condition={spec['condition']} — impossible to satisfy "
            f"after={spec['after']} dep_statuses={[
                self.state.jobs.get(d).status if self.state.jobs.get(d) else 'missing'
                for d in spec['after']
            ]}"
        )
        # Treat rejection as terminal: downstream all_terminal joins and task
        # completion checks must observe this job is now resolved.
        self._check_waiting_specs(completed_job_id=job_id)

    def _get_observation_thresholds(self, bundle_url: str, data: dict | None = None) -> tuple[int, int]:
        default_accumulate = 20
        default_cooldown = 30 * 60

        bundle_sha = (data or {}).get("bundle_sha") or ""
        cache_keys = [f"{bundle_url}@{bundle_sha}", bundle_url] if bundle_sha else [bundle_url]
        obs_cfg = (data or {}).get("observation_config") or {}
        if isinstance(obs_cfg, dict) and obs_cfg:
            accumulate = int(obs_cfg.get("accumulate", default_accumulate))
            cooldown_minutes = int(obs_cfg.get("cooldown_minutes", 30))
            cfg = {
                "accumulate": accumulate,
                "cooldown_seconds": cooldown_minutes * 60,
            }
            self._bundle_observation_config[cache_keys[0]] = cfg
            return cfg["accumulate"], cfg["cooldown_seconds"]

        for key in cache_keys:
            if key in self._bundle_observation_config:
                cfg = self._bundle_observation_config[key]
                return cfg.get("accumulate", default_accumulate), cfg.get("cooldown_seconds", default_cooldown)

        return default_accumulate, default_cooldown

    def _check_observation_threshold(self, data: dict) -> None:
        job_id = data.get("job_id", "")
        job = self.state.jobs.get(job_id)
        if not job:
            return
        bundle_url = job.bundle_url
        if not bundle_url:
            return

        count = self.state.bundle_observations.get(bundle_url, 0)
        last_review = self.state.bundle_last_review.get(bundle_url, 0.0)
        accumulate_threshold, cooldown_seconds = self._get_observation_thresholds(bundle_url, data)

        if count >= accumulate_threshold and time.monotonic() - last_review > cooldown_seconds:
            self._spawn_review_task(bundle_url)
            self.state.bundle_observations[bundle_url] = 0
            self.state.bundle_last_review[bundle_url] = time.monotonic()

    def _spawn_review_task(self, bundle_url: str) -> None:
        # TODO(event-sourcing): bundle_observations reset and bundle_last_review update
        # are direct in-memory mutations not backed by a Pasloe event. If the process
        # crashes after _spawn_review_task() but before _drain() persists the queued
        # orchestrator.task.created, the review task is silently lost. The system
        # self-heals on the next incoming observation event (bundle_observations stays
        # above threshold and bundle_last_review rebuilds to 0.0), but there is a gap
        # window. Proper fix: emit supervisor.observation_review.spawned and handle it
        # in state.py apply() to make the reset fully event-sourced.
        task_id = str(uuid.uuid4())
        job_id = str(uuid.uuid4())
        goal = "Review recent observations and suggest improvements for bundle"

        self._emit("orchestrator.task.created", {
            "task_id": task_id,
            "goal": goal,
            "bundle": bundle_url,
            "trigger": "observation_threshold",
            # P2-B: review task exits via implementer, not evaluator
            "default_exit_role": "implementer",
        })
        self.state.tasks[task_id] = TaskState(
            task_id=task_id, goal=goal, bundle_url=bundle_url,
            default_exit_role="implementer",
        )
        add_job_to_state(
            self.state,
            job_id=job_id,
            task_id=task_id,
            role="optimizer",
            bundle_url=bundle_url,
            workspace_repo=bundle_url,
            goal=goal,
        )
        logger.info(
            f"Spawned Review Task {task_id[:8]} (optimizer) for bundle {bundle_url}"
        )

    def _launch_job(self, job: JobState) -> None:

        # For root jobs (trigger-created) that were added without a queued event,
        # emit one now before dequeuing.
        if "supervisor.job.queued" not in job._seen_events:
            self._emit("supervisor.job.queued", {
                "job_id": job.job_id,
                "task_id": job.task_id,
                "role": job.role,
                "queued_at": job._queued_at,
            })

        # Emit dequeued(launching) — dequeue from ready queue to start pod
        wait_ms = int((time.time() - job._queued_at) * 1000) if job._queued_at else 0
        self._emit("supervisor.job.dequeued", {
            "job_id": job.job_id,
            "reason": "launching",
            "wait_ms": wait_ms,
        })

        try:
            pod_id = self._jobs.launch_job(
                job, on_exit=self._on_pod_exit, emit_event=self._emit
            )
            job.pod_id = pod_id
            job.status = "active"
            logger.info(f"Launched Job {job.job_id[:8]} in pod {pod_id}")
        except Exception as exc:
            pod_id = job.pod_id or f"yoitsu-{job.job_id[:12]}"
            logger.error(f"Failed to launch Job {job.job_id[:8]}: {exc}")
            self._emit("supervisor.job.failed", {
                "job_id": job.job_id,
                "task_id": job.task_id,
                "pod_id": pod_id,
                "reason": f"launch_failed: {exc}",
            })
            job.status = "failed"
            job.cause = "supervisor"

    # ------------------------------------------------------------------
    # Container primitives — ControlPlane forwards Coordinator requests here.
    # Enforces per-task/bundle policy (e.g. allowed_images) before touching
    # the Supervisor runtime.
    # ------------------------------------------------------------------

    def resolve_pod_by_token(self, token: str) -> str | None:
        return self._jobs.resolve_pod_by_token(token)

    def start_container_in_pod(
        self,
        pod_id: str,
        *,
        name: str,
        image: str,
        env: dict[str, str],
        volumes: list[str],
        command: list[str] | None = None,
        ports: list[str] | None = None,
    ) -> str:
        self._check_image_allowed(pod_id, image)
        return self._jobs.start_container_in_pod(
            pod_id,
            name=name,
            image=image,
            env=env,
            volumes=volumes,
            command=command,
            ports=ports,
        )

    def stop_container(self, pod_id: str, container_id: str) -> bool:
        return self._jobs.stop_container(pod_id, container_id)

    def get_container_status(self, pod_id: str, container_id: str) -> dict:
        return self._jobs.get_container_status(pod_id, container_id)

    def _check_image_allowed(self, pod_id: str, image: str) -> None:
        """Phase 2: enforce bundle envelope.allowed_images. Phase 1: no-op."""
        import fnmatch

        job = next(
            (j for j in self.state.jobs.values() if j.pod_id == pod_id),
            None,
        )
        if job is None:
            return
        allowed: list[str] = []
        if not allowed:
            return
        if not any(fnmatch.fnmatch(image, pattern) for pattern in allowed):
            raise PermissionError(
                f"Image {image!r} is not in the bundle's allowed_images list"
            )

    def register_bundle_env(
        self,
        bundle_url: str,
        task_environment: dict,
        bundle_ref: str = "",
        scheduling: dict | None = None,
    ) -> None:
        """Register a bundle's task_environment section for later task_env_ref synthesis.

        Called during bundle pre-load (before triggers arrive). The stored env
        serves as the default when a trigger does not supply its own task_env.
        """
        key = self._bundle_env_key(bundle_url, bundle_ref)
        self._bundle_env_overrides[key] = dict(task_environment)
        if scheduling:
            self._bundle_scheduling_config[key] = dict(scheduling)

    def pending_bundle_envs(self) -> set[str]:
        """Return bundle_urls whose task_environment still needs loading.

        Called by ControlPlane in each tick. ControlPlane fetches bundle.yaml
        from the git repo, extracts task_environment, and calls
        register_bundle_env() for each.
        """
        return self._pending_bundle_envs.copy()

    def mark_bundle_env_loaded(self, bundle_url: str, bundle_ref: str = "") -> None:
        """Remove a bundle_url from the pending set after successful load."""
        self._pending_bundle_envs.discard(self._bundle_env_key(bundle_url, bundle_ref))

    @staticmethod
    def _bundle_env_key(bundle_url: str, bundle_ref: str = "") -> str:
        return f"{bundle_url}{_BUNDLE_ENV_REF_SEP}{bundle_ref}" if bundle_ref else bundle_url

    def _max_concurrent_jobs_for_bundle(self, bundle_url: str, bundle_ref: str = "") -> int | None:
        for key in (self._bundle_env_key(bundle_url, bundle_ref), bundle_url):
            cfg = self._bundle_scheduling_config.get(key)
            if not isinstance(cfg, dict):
                continue
            value = cfg.get("max_concurrent_jobs")
            if value is None:
                continue
            try:
                limit = int(value)
            except (TypeError, ValueError):
                return None
            return limit if limit > 0 else None
        return None

    def _active_jobs_for_bundle(self, bundle_url: str, bundle_ref: str = "") -> int:
        return sum(
            1
            for job in self.state.jobs.values()
            if job.status == "active"
            and job.bundle_url == bundle_url
            and (not bundle_ref or job.bundle_ref == bundle_ref)
        )

    @staticmethod
    def split_bundle_env_key(key: str) -> tuple[str, str]:
        """Split the ControlPlane bundle-env queue key into url/ref parts."""
        if _BUNDLE_ENV_REF_SEP not in key:
            return key, ""
        bundle_url, bundle_ref = key.rsplit(_BUNDLE_ENV_REF_SEP, 1)
        return bundle_url, bundle_ref

    @staticmethod
    def _merge_task_env(bundle_env: dict | None, trigger_env: Any) -> dict | None:
        """Merge bundle-declared task_environment with trigger-supplied task_env.

        Priority: trigger fields override bundle fields. If neither is present,
        returns None.
        """
        if not bundle_env and not trigger_env:
            return None

        result: dict = {}

        # bundle.yaml fields -> task_env_ref keys mapping
        if bundle_env:
            save = bundle_env.get("save")
            if isinstance(save, dict):
                result["save_ref"] = {
                    "uri": save.get("uri", ""),
                    "digest": save.get("digest", ""),
                    "size": save.get("size", 0),
                }
            mods = bundle_env.get("mods")
            if isinstance(mods, dict):
                result["mods_ref"] = mods
            if bundle_env.get("factorio_version"):
                result["factorio_version"] = bundle_env["factorio_version"]
            if bundle_env.get("scenario"):
                result["scenario"] = bundle_env["scenario"]
            if bundle_env.get("map_seed") is not None:
                result["map_seed"] = str(bundle_env["map_seed"])
            acceptance = bundle_env.get("acceptance")
            if isinstance(acceptance, dict):
                result["acceptance_ref"] = {
                    "repo": acceptance.get("repo", ""),
                    "sha": acceptance.get("sha", ""),
                }
                if acceptance.get("path"):
                    result["acceptance_ref"]["path"] = acceptance["path"]
            budget = bundle_env.get("budget")
            if isinstance(budget, dict):
                result["budget"] = {
                    k: v for k, v in budget.items()
                    if k in ("wall_seconds", "ticks") and v is not None
                }

        # Trigger task_env overrides bundle defaults field-by-field.
        # Normalize map_seed to str for consistent comparison.
        if isinstance(trigger_env, dict):
            for key in ("save_ref", "mods_ref", "factorio_version", "scenario",
                        "map_seed", "acceptance_ref", "budget", "case_id", "audit_run"):
                if key in trigger_env and trigger_env[key] is not None:
                    if key == "map_seed":
                        result[key] = str(trigger_env[key])
                    else:
                        result[key] = trigger_env[key]

        return result if result else None

    @staticmethod
    def _stable_id(*parts: str) -> str:
        seed = "|".join(parts)
        return str(uuid.uuid5(uuid.NAMESPACE_URL, seed))

    @staticmethod
    def _event_payload(event: dict) -> tuple[dict, str]:
        if "data" in event and isinstance(event.get("data"), dict):
            return event.get("data") or {}, str(event.get("id", ""))
        return event, str(event.get("id", ""))
