"""Trenni event consumer + scheduling engine.

Runs in a background thread. Polls Pasloe for new events, applies them
to TrenniState, launches pending Jobs, and performs supervisor backfill.
"""

from __future__ import annotations

import time
import uuid

from loguru import logger

from yoitsu_contracts.client import PasloeClient

from trenni.pod_manager import PodManager
from trenni.settings import TrenniSettings
from trenni.state import (
    JobState,
    TaskState,
    TrenniState,
    _OBSERVATION_DIAGNOSTICS,
    add_job_to_state,
    apply,
    synthesize_job_terminal,
)


class Supervisor:
    def __init__(self, settings: TrenniSettings, pod_manager: PodManager) -> None:
        self._settings = settings
        self._pasloe = PasloeClient(settings.pasloe_url, source_id="trenni")
        self._pod = pod_manager
        self.state = TrenniState()
        # task IDs for which orchestrator.task.created has been emitted to Pasloe
        self._emitted_task_events: set[str] = set()
        # task IDs for which orchestrator.task.completed/failed has been emitted
        self._emitted_task_terminals: set[str] = set()
        # job_id → (monotonic exit time, coordinator exit code)
        self._pod_exit_times: dict[str, tuple[float, int]] = {}
        # pod_id → coordinator container name
        self._coordinator_containers: dict[str, str] = {}
        # bundle_url → BundleObservation config cache
        self._bundle_observation_config: dict[str, dict] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def rebuild_state(self) -> None:
        """Full replay from the beginning of the event log (crash recovery)."""
        logger.info("Rebuilding state from event log…")
        cursor = None
        count = 0
        while True:
            events, cursor = self._pasloe.poll_events(cursor=cursor, limit=500)
            for event in events:
                apply(self.state, event)
                etype = event.get("type", "")
                if etype == "orchestrator.task.created":
                    tid = (event.get("data") or {}).get("task_id", "")
                    if tid:
                        self._emitted_task_events.add(tid)
                elif etype in ("orchestrator.task.completed", "orchestrator.task.failed"):
                    tid = (event.get("data") or {}).get("task_id", "")
                    if tid:
                        self._emitted_task_terminals.add(tid)
                self._dispatch(event, replay=True)
            count += len(events)
            if not cursor:
                break
        logger.info(
            f"State rebuilt: {len(self.state.tasks)} tasks, "
            f"{len(self.state.jobs)} jobs, {count} events replayed"
        )

    def run(self) -> None:
        """Main event loop. Blocks forever."""
        self.rebuild_state()
        self._pasloe.register_source(metadata={"component": "trenni"})
        logger.info("Trenni supervisor running")

        while True:
            try:
                self._tick()
            except Exception as exc:
                logger.error(f"Supervisor tick error: {exc}")
            time.sleep(self._settings.poll_interval_seconds)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _tick(self) -> None:
        events, _ = self._pasloe.poll_events(cursor=self.state.cursor)
        for event in events:
            apply(self.state, event)
            self._dispatch(event, replay=False)
        self._launch_ready_jobs()
        self._backfill_supervisor_terminals()
        self._emit_pending_task_terminals()

    def _dispatch(self, event: dict, *, replay: bool) -> None:
        """Handle side effects for specific event types."""
        event_type: str = event.get("type", "")

        if event_type in ("trigger.manual.received", "trigger.external.received"):
            self._handle_trigger(event)

        elif event_type == "agent.job.spawn_request":
            self._handle_spawn_request(event)

        elif (
            not replay
            and event_type.startswith("observation.")
            and event_type not in _OBSERVATION_DIAGNOSTICS
        ):
            data: dict = event.get("data") or {}
            self._check_observation_threshold(data)

    def _handle_trigger(self, event: dict) -> None:
        """Create Task + root Job for a trigger event (idempotent)."""
        data, event_id = self._event_payload(event)
        task_id = data.get("task_id") or ""
        if not task_id:
            task_id = self._stable_id("task", "trigger", event_id, data.get("goal", ""))
        bundle_url = data.get("bundle_url", "")
        target_repo = data.get("target_repo") or bundle_url
        goal = data.get("goal", "")
        role = data.get("role", "worker")

        # Emit task created (idempotent: apply() already populated state.tasks,
        # so check _emitted_task_events instead)
        if task_id not in self._emitted_task_events:
            self._pasloe.append_event("orchestrator.task.created", data={
                "task_id": task_id,
                "goal": goal,
                "bundle": bundle_url,
                "trigger": "manual",
            })
            self._emitted_task_events.add(task_id)
            if task_id not in self.state.tasks:
                self.state.tasks[task_id] = TaskState(
                    task_id=task_id, goal=goal, bundle_url=bundle_url
                )

        # Idempotent: skip if task already has jobs
        if self.state.tasks[task_id].jobs:
            return

        job_id = self._stable_id("job", "root", task_id, role)
        add_job_to_state(
            self.state,
            job_id=job_id,
            task_id=task_id,
            role=role,
            bundle_url=bundle_url,
            target_repo=target_repo,
            goal=goal,
        )
        logger.info(f"Created Job {job_id[:8]} for Task {task_id[:8]} role={role!r}")

    def _handle_spawn_request(self, event: dict) -> None:
        """Create child Jobs from an agent.job.spawn_request event."""
        data, event_id = self._event_payload(event)
        parent_job_id = data.get("job_id", "")
        parent_job = self.state.jobs.get(parent_job_id)
        tasks = data.get("tasks") or []

        for index, task_spec in enumerate(tasks):
            goal = task_spec.get("goal", "")
            role = task_spec.get("role", "worker")
            bundle_url = task_spec.get("bundle_url", "")
            if not bundle_url and parent_job:
                bundle_url = parent_job.bundle_url
            target_repo = task_spec.get("target_repo", "")
            if not target_repo and parent_job:
                target_repo = parent_job.target_repo
            if not target_repo:
                target_repo = bundle_url

            task_id = task_spec.get("task_id") or self._stable_id(
                "task",
                "spawn",
                event_id,
                str(index),
                parent_job_id,
                goal,
                role,
                bundle_url,
                target_repo,
            )
            job_id = self._stable_id("job", "spawn", task_id, role)

            if task_id not in self._emitted_task_events:
                self._pasloe.append_event("orchestrator.task.created", data={
                    "task_id": task_id,
                    "goal": goal,
                    "bundle": bundle_url,
                    "trigger": f"spawn_from_{parent_job_id[:8]}",
                })
                self._emitted_task_events.add(task_id)
                if task_id not in self.state.tasks:
                    self.state.tasks[task_id] = TaskState(
                        task_id=task_id, goal=goal, bundle_url=bundle_url
                    )

            add_job_to_state(
                self.state,
                job_id=job_id,
                task_id=task_id,
                role=role,
                bundle_url=bundle_url,
                target_repo=target_repo,
                goal=goal,
            )
            logger.info(
                f"Spawned Job {job_id[:8]} task={task_id[:8]} role={role!r} "
                f"from {parent_job_id[:8]}"
            )

    def _get_observation_thresholds(self, bundle_url: str) -> tuple[int, int]:
        """Get observation accumulate threshold and cooldown (seconds) from bundle.

        Returns (accumulate, cooldown_seconds). Uses defaults if bundle.yaml unavailable.
        """
        # Check cache first
        if bundle_url in self._bundle_observation_config:
            cfg = self._bundle_observation_config[bundle_url]
            return cfg.get("accumulate", 20), cfg.get("cooldown_seconds", 30 * 60)

        # Default thresholds
        default_accumulate = 20
        default_cooldown = 30 * 60  # 30 minutes

        # Try to fetch bundle.yaml from GitHub raw URL
        import urllib.request
        import yaml

        raw_url = None
        if bundle_url.startswith("https://github.com/"):
            # Convert https://github.com/org/repo.git to raw URL
            # Pattern: https://raw.githubusercontent.com/org/repo/main/bundle.yaml
            parts = bundle_url.replace("https://github.com/", "").replace(".git", "").split("/")
            if len(parts) >= 2:
                org, repo = parts[0], parts[1]
                raw_url = f"https://raw.githubusercontent.com/{org}/{repo}/main/bundle.yaml"

        if raw_url:
            try:
                req = urllib.request.Request(raw_url)
                with urllib.request.urlopen(req, timeout=10) as resp:
                    raw = yaml.safe_load(resp.read()) or {}
                obs_cfg = raw.get("observation", {})
                accumulate = obs_cfg.get("accumulate", default_accumulate)
                cooldown_minutes = obs_cfg.get("cooldown_minutes", 30)
                cooldown_seconds = cooldown_minutes * 60
                self._bundle_observation_config[bundle_url] = {
                    "accumulate": accumulate,
                    "cooldown_seconds": cooldown_seconds,
                }
                logger.info(f"Cached observation config for {bundle_url}: "
                            f"accumulate={accumulate}, cooldown={cooldown_minutes}min")
                return accumulate, cooldown_seconds
            except Exception as exc:
                logger.warning(f"Could not fetch bundle.yaml from {raw_url}: {exc}")

        # Fallback to defaults
        self._bundle_observation_config[bundle_url] = {
            "accumulate": default_accumulate,
            "cooldown_seconds": default_cooldown,
        }
        return default_accumulate, default_cooldown

    def _check_observation_threshold(self, data: dict) -> None:
        """Spawn a Review Task if observation accumulation threshold is reached."""
        job_id = data.get("job_id", "")
        job = self.state.jobs.get(job_id)
        if not job:
            return
        bundle_url = job.bundle_url
        if not bundle_url:
            return

        count = self.state.bundle_observations.get(bundle_url, 0)
        last_review = self.state.bundle_last_review.get(bundle_url, 0.0)

        # Read thresholds from bundle config
        accumulate_threshold, cooldown_seconds = self._get_observation_thresholds(bundle_url)

        if count >= accumulate_threshold and time.monotonic() - last_review > cooldown_seconds:
            self._spawn_review_task(bundle_url)
            self.state.bundle_observations[bundle_url] = 0
            self.state.bundle_last_review[bundle_url] = time.monotonic()

    def _spawn_review_task(self, bundle_url: str) -> None:
        task_id = str(uuid.uuid4())
        job_id = str(uuid.uuid4())
        goal = f"Review recent observations and suggest improvements for bundle"

        self._pasloe.append_event("orchestrator.task.created", data={
            "task_id": task_id,
            "goal": goal,
            "bundle": bundle_url,
            "trigger": "observation_threshold",
        })
        self.state.tasks[task_id] = TaskState(
            task_id=task_id, goal=goal, bundle_url=bundle_url
        )
        add_job_to_state(
            self.state,
            job_id=job_id,
            task_id=task_id,
            role="optimizer",
            bundle_url=bundle_url,
            target_repo=bundle_url,
            goal=goal,
        )
        logger.info(
            f"Spawned Review Task {task_id[:8]} (optimizer) for bundle {bundle_url}"
        )

    def _launch_ready_jobs(self) -> None:
        """Launch all pending Jobs."""
        for job in list(self.state.jobs.values()):
            if job.status == "pending":
                self._launch_job(job)

    def _launch_job(self, job: JobState) -> None:
        pod_id = f"yoitsu-{job.job_id[:12]}"
        try:
            self._pod.create_pod(pod_id)
            job.pod_id = pod_id
            coordinator_name = self._pod.start_coordinator(pod_id, job)
            self._coordinator_containers[pod_id] = coordinator_name

            self._pasloe.append_event("supervisor.job.launched", data={
                "job_id": job.job_id,
                "task_id": job.task_id,
                "pod_id": pod_id,
                "role": job.role,
            })
            job.status = "active"

            self._pod.watch_pod_async(
                pod_id, job.job_id, coordinator_name,
                on_exit=self._on_pod_exit,
            )
            logger.info(f"Launched Job {job.job_id[:8]} in pod {pod_id}")
        except Exception as exc:
            logger.error(f"Failed to launch Job {job.job_id[:8]}: {exc}")
            self._pasloe.append_event("supervisor.job.failed", data={
                "job_id": job.job_id,
                "task_id": job.task_id,
                "pod_id": pod_id,
                "reason": f"launch_failed: {exc}",
            })
            job.status = "failed"
            job.cause = "supervisor"

    def _on_pod_exit(self, pod_id: str, job_id: str, exit_code: int) -> None:
        """Called by pod_manager background thread when Coordinator exits."""
        logger.info(f"Pod {pod_id} exited (job={job_id[:8]}, code={exit_code})")
        self._pod_exit_times[job_id] = (time.monotonic(), exit_code)

    def _backfill_supervisor_terminals(self) -> None:
        """After the backfill window, emit supervisor terminal events for jobs
        whose pods exited without a proper runtime.* terminal event."""
        now = time.monotonic()
        window = self._settings.supervisor_backfill_seconds
        to_remove: list[str] = []

        for job_id, (exit_time, exit_code) in list(self._pod_exit_times.items()):
            if now - exit_time < window:
                continue

            job = self.state.jobs.get(job_id)
            if job is None:
                to_remove.append(job_id)
                continue

            # Query Pasloe for what terminal events arrived for this job
            job_events = self._pasloe.query_job_events(job_id)
            event_types = {e.get("event_type", "") for e in job_events}

            has_runtime_completed = "runtime.job.completed" in event_types
            has_any_terminal = bool(
                event_types & {"runtime.job.completed", "runtime.job.failed", "agent.job.failed"}
            )

            if has_runtime_completed and exit_code != 0:
                # Post-success crash: runtime terminal already exists, so only
                # record a diagnostic when the coordinator exited abnormally.
                self._pasloe.append_event(
                    "supervisor.coordinator_post_completion_crash",
                    data={
                        "job_id": job_id,
                        "pod_id": job.pod_id or "",
                        "exit_code": str(exit_code),
                    },
                )
                logger.warning(
                    f"Job {job_id[:8]}: coordinator exited with code {exit_code} "
                    "after runtime.job.completed (post-success phase) — not "
                    "changing terminal state"
                )
            elif has_runtime_completed:
                logger.info(
                    f"Job {job_id[:8]}: coordinator exited cleanly after "
                    "runtime.job.completed"
                )
            elif not has_any_terminal:
                # True failure: emit supervisor.job.failed
                self._pasloe.append_event("supervisor.job.failed", data={
                    "job_id": job_id,
                    "pod_id": job.pod_id or "",
                    "reason": f"pod_exited_without_terminal_event:exit_code={exit_code}",
                })
                logger.error(
                    f"Job {job_id[:8]}: pod exited with code {exit_code} without "
                    "terminal event → supervisor.job.failed"
                )

            # Destroy pod
            if job.pod_id:
                try:
                    self._pod.destroy_pod(job.pod_id)
                except Exception as exc:
                    logger.warning(f"Failed to destroy pod {job.pod_id}: {exc}")

            to_remove.append(job_id)

        for job_id in to_remove:
            self._pod_exit_times.pop(job_id, None)

    def _emit_pending_task_terminals(self) -> None:
        """Emit orchestrator.task.completed/failed for tasks whose status just changed."""
        for task_id, task in self.state.tasks.items():
            if task.status not in ("completed", "failed"):
                continue
            if task_id in self._emitted_task_terminals:
                continue
            event_type = f"orchestrator.task.{task.status}"
            self._pasloe.append_event(event_type, data={
                "task_id": task_id,
                "goal": task.goal,
                "bundle": task.bundle_url,
            })
            self._emitted_task_terminals.add(task_id)
            logger.info(f"Task {task_id[:8]} → {event_type}")

    @staticmethod
    def _stable_id(*parts: str) -> str:
        seed = "|".join(parts)
        return str(uuid.uuid5(uuid.NAMESPACE_URL, seed))

    @staticmethod
    def _event_payload(event: dict) -> tuple[dict, str]:
        """Accept either a full event dict or a raw payload dict."""
        if "data" in event and isinstance(event.get("data"), dict):
            return event.get("data") or {}, str(event.get("id", ""))
        return event, str(event.get("id", ""))
