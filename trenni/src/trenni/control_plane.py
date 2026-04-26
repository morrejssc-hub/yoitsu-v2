"""Trenni ControlPlane: outermost layer owning all Pasloe and external I/O.

Orchestrates Orchestrator by feeding it events, draining its emission queue,
and writing to Pasloe. Orchestrator never imports or calls Pasloe directly.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time

from loguru import logger

from yoitsu_contracts.client import PasloeClient
from yoitsu_contracts.events import EventTypes, TrenniControlPlaneData, event_data

from trenni.settings import TrenniSettings
from trenni.orchestrator import Orchestrator
from trenni.state import project_evolution


_REQUIRED_PASLOE_SOURCE_IDS = ("trenni", "coordinator", "runner")
_NO_CHECKPOINT = object()


class ControlPlane:
    def __init__(self, settings: TrenniSettings, orchestrator: Orchestrator) -> None:
        self._settings = settings
        self._pasloe = PasloeClient(settings.pasloe_url, source_id="trenni")
        self._tm = orchestrator
        self._last_checkpoint_ts: float = 0.0
        self._last_watchdog_ts: float = 0.0
        self._paused = threading.Event()  # set = paused, clear = running
        self._startup_cursor: str | None = None

    # ------------------------------------------------------------------
    # Lifecycle control — called from API thread
    # ------------------------------------------------------------------

    @property
    def is_paused(self) -> bool:
        return self._paused.is_set()

    def pause(self, reason: str = "manual_pause") -> None:
        if self._paused.is_set():
            return
        self._paused.set()
        logger.info(f"ControlPlane paused: {reason}")
        self._emit_lifecycle(EventTypes.TRENNI_CONTROL_PLANE_PAUSED, reason=reason)

    def resume(self, reason: str = "manual_resume") -> None:
        if not self._paused.is_set():
            return
        self._paused.clear()
        logger.info(f"ControlPlane resumed: {reason}")
        self._emit_lifecycle(EventTypes.TRENNI_CONTROL_PLANE_RESUMED, reason=reason)

    def _emit_lifecycle(self, event_type: str, reason: str = "", *, fatal: bool = False) -> str:
        state = self._tm.state
        try:
            return self._pasloe.append_event(event_type, data=event_data(TrenniControlPlaneData(
                reason=reason,
                tasks_known=len(state.tasks),
                jobs_known=len(state.jobs),
            )))
        except Exception as exc:
            if fatal:
                raise
            logger.warning(f"Failed to emit {event_type}: {exc}")
            return ""

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def rebuild_state(self) -> None:
        """Rebuild state from checkpoint + incremental replay.

        Startup is checkpoint-bound: if no checkpoint exists, this process is a
        fresh instance and starts from empty state at the current startup cursor.
        It does not replay old Pasloe history.
        """
        cursor = self._load_checkpoint()
        if cursor is _NO_CHECKPOINT:
            self._tm.deserialize_state({})
            self._tm.state.cursor = self._startup_cursor
            logger.info(
                "No checkpoint found; treating this as a fresh Trenni start "
                f"(cursor={self._startup_cursor!r})"
            )
            total = 0
        else:
            logger.info(f"Rebuilding state from checkpoint cursor={cursor!r}…")
            total = 0
            while True:
                events, next_cursor = self._pasloe.poll_events(cursor=cursor, limit=500)
                self._tm.replay(events)
                total += len(events)
                cursor = next_cursor
                if not cursor:
                    break
        state = self._tm.state
        logger.info(
            f"State rebuilt: {len(state.tasks)} tasks, "
            f"{len(state.jobs)} jobs, {total} events replayed"
        )
        self._tm.emit_pending_task_creations()
        self._drain()
        # Pre-load task_environment for all known bundles after replay.
        # After checkpoint restore, _bundle_env_overrides is already populated,
        # so this only loads for bundles not yet registered (cold start or new bundles).
        for key in self._all_known_bundle_urls():
            bundle_url, bundle_ref = self._tm.split_bundle_env_key(key)
            self._load_single_bundle_env(bundle_url, bundle_ref=bundle_ref)

    def _rebuild_with_retry(self, *, max_attempts: int = 30, backoff: float = 2.0) -> None:
        """Wrap ``rebuild_state`` with retry on Pasloe connection failures.

        During cold startup Pasloe may not be ready yet. Rather than crashing
        the entire control-plane thread, retry with exponential backoff.
        """
        attempt = 0
        while True:
            attempt += 1
            try:
                self.rebuild_state()
                return
            except Exception as exc:
                if attempt >= max_attempts:
                    logger.error(f"rebuild_state failed after {max_attempts} attempts, giving up")
                    raise
                logger.warning(
                    f"rebuild_state attempt {attempt}/{max_attempts} failed: {exc}"
                )
                time.sleep(backoff)

    def _load_checkpoint(self) -> str | None | object:
        """Restore the latest checkpoint and return its cursor.

        Missing checkpoint means fresh startup. Lookup/load failures are fatal:
        falling back to a full historical replay would violate startup semantics.
        """
        try:
            ckpt = self._pasloe.find_latest_event(EventTypes.TRENNI_CHECKPOINT_WRITTEN)
        except Exception as exc:
            raise RuntimeError(f"checkpoint lookup failed: {exc}") from exc
        if not ckpt:
            return _NO_CHECKPOINT
        try:
            payload = ckpt.get("data") or {}
            state_data = json.loads(payload["state_json"])
            self._tm.deserialize_state(state_data)
            cursor = payload.get("cursor") or self._event_cursor(ckpt)
            events_seen = payload.get("events_seen", "?")
            logger.info(
                f"Loaded checkpoint: cursor={cursor!r} events_seen={events_seen}"
            )
            return cursor
        except Exception as exc:
            raise RuntimeError(f"checkpoint load failed: {exc}") from exc

    # ------------------------------------------------------------------
    # Container API forwarding — Coordinator requests arrive here and are
    # funneled through Orchestrator (policy) → Supervisor (runtime).
    # ------------------------------------------------------------------

    def resolve_pod_by_token(self, token: str) -> str | None:
        return self._tm.resolve_pod_by_token(token)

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
        container_id = self._tm.start_container_in_pod(
            pod_id,
            name=name,
            image=image,
            env=env,
            volumes=volumes,
            command=command,
            ports=ports,
        )
        self._emit_supervisor(
            EventTypes.SUPERVISOR_CONTAINER_STARTED,
            pod_id=pod_id,
            container_id=container_id,
            name=name,
            image=image,
        )
        return container_id

    def stop_container(self, pod_id: str, container_id: str) -> None:
        removed = self._tm.stop_container(pod_id, container_id)
        if removed:
            self._emit_supervisor(
                EventTypes.SUPERVISOR_CONTAINER_STOPPED,
                pod_id=pod_id,
                container_id=container_id,
            )
        else:
            logger.warning(
                f"stop_container skipped audit emit: pod={pod_id} "
                f"container={container_id[:12]} did not exist or rm failed"
            )

    def get_container_status(self, pod_id: str, container_id: str) -> dict:
        return self._tm.get_container_status(pod_id, container_id)

    def get_evolution_state(self) -> dict:
        """Return the evolution projection rebuilt from Pasloe events."""
        events: list[dict] = []
        cursor: str | None = None
        while True:
            batch, next_cursor = self._pasloe.poll_events(
                cursor=cursor,
                limit=500,
                type_prefix="evolution.",
            )
            events.extend(batch)
            cursor = next_cursor
            if not cursor:
                break
        return project_evolution(events).to_dict()

    def run(self) -> None:
        """Main event loop. Blocks forever."""
        self._startup()
        logger.info("Trenni ControlPlane running")

        while True:
            try:
                self._tick()
            except Exception as exc:
                logger.error(f"ControlPlane tick error: {exc}")
            time.sleep(self._settings.poll_interval_seconds)

    def _startup(self) -> None:
        """One-shot startup sequence before the active tick loop begins."""
        self._configure_pasloe_push_keys_from_env()
        started_id = self._emit_lifecycle(
            EventTypes.TRENNI_CONTROL_PLANE_STARTED,
            reason="startup",
            fatal=True,
        )
        self._startup_cursor = self._find_lifecycle_cursor(
            EventTypes.TRENNI_CONTROL_PLANE_STARTED,
            started_id,
        )
        self._rebuild_with_retry()
        self._write_checkpoint(fatal=True)
        self._emit_lifecycle(
            EventTypes.TRENNI_CONTROL_PLANE_INITED,
            reason="checkpoint_written",
            fatal=True,
        )

    def _configure_pasloe_push_keys_from_env(self) -> dict[str, str]:
        """Read internal source push keys from environment and pass them down."""
        keys: dict[str, str] = {}
        missing: list[str] = []
        shared_key = os.environ.get("PASLOE_PUSH_KEY", "")
        for source_id in _REQUIRED_PASLOE_SOURCE_IDS:
            env_name = self._push_key_env_name(source_id)
            key = shared_key or os.environ.get(env_name, "")
            if not key:
                missing.append(env_name)
                continue
            keys[source_id] = key
        if missing:
            raise RuntimeError(
                "Missing required Pasloe push key environment variables: "
                + ", ".join(missing)
                + " or PASLOE_PUSH_KEY"
            )
        if hasattr(self._tm, "configure_pasloe_push_keys"):
            self._tm.configure_pasloe_push_keys(keys)
        logger.info("Loaded Pasloe internal source push keys from environment")
        return keys

    @staticmethod
    def _push_key_env_name(source_id: str) -> str:
        normalized = re.sub(r"[^A-Za-z0-9]", "_", source_id).upper()
        return f"PASLOE_PUSH_KEY_{normalized}"

    def _find_lifecycle_cursor(self, event_type: str, event_id: str) -> str | None:
        if not event_id:
            return None
        try:
            event = self._pasloe.find_latest_event(event_type)
        except Exception as exc:
            raise RuntimeError(f"failed to resolve startup cursor: {exc}") from exc
        if not event:
            raise RuntimeError(f"failed to resolve startup cursor: {event_type} not found")
        if event.get("id") != event_id:
            logger.warning(
                f"Resolved latest {event_type} id={event.get('id')} but startup emitted id={event_id}"
            )
        ts = event.get("ts")
        if not ts:
            raise RuntimeError(f"failed to resolve startup cursor: {event_type} has no ts")
        return self._event_cursor(event)

    @staticmethod
    def _event_cursor(event: dict) -> str:
        ts = event.get("ts")
        event_id = event.get("id")
        if not ts or not event_id:
            raise RuntimeError("event cannot be used as cursor without ts and id")
        return f"{ts}|{event_id}"

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _tick(self) -> None:
        # Poll new events from Pasloe, process them in Orchestrator
        events, _ = self._pasloe.poll_events(cursor=self._tm.state.cursor)
        # Pre-load bundle envs for any new trigger bundle_urls so the very
        # first task benefits from bundle defaults (avoids first-task lag).
        self._preload_trigger_bundle_envs(events)
        self._tm.process_events(events)
        self._drain()

        # Launch any jobs Orchestrator decided to start (skipped when paused)
        if not self._paused.is_set():
            self._tm.launch_ready_jobs()
            self._drain()

        # Backfill: query Pasloe for late-arriving terminal events
        self._backfill()

        # Emit task-level terminal events
        self._tm.emit_pending_task_terminals()
        self._drain()

        # Emit task-level pending events (exit job failed)
        self._tm.emit_pending_task_pending()
        self._drain()

        # Periodic hooks — low frequency, lightweight
        now = time.monotonic()
        if now - self._last_watchdog_ts >= self._settings.watchdog_check_interval_seconds:
            for task_id in self._tm.scan_stalled_tasks(
                time.time(), self._settings.watchdog_timeout_seconds
            ):
                self._tm.recover_stalled_task(task_id)
            self._drain()
            self._last_watchdog_ts = now

        if (
            self._settings.checkpoint_enabled
            and now - self._last_checkpoint_ts >= self._settings.checkpoint_interval_seconds
        ):
            self._write_checkpoint()
            self._last_checkpoint_ts = now

        # Load task_environment for any new bundle_urls seen by the Orchestrator.
        self._load_pending_bundle_envs()

    def _drain(self) -> None:
        """Flush Orchestrator's pending emissions to Pasloe.

        Processes one event at a time. On failure, re-queues the unsent
        events at the front of the emission buffer so the next tick retries
        without losing them.
        """
        batch = self._tm.drain_emissions()
        for i, (event_type, data) in enumerate(batch):
            try:
                self._pasloe.append_event(event_type, data=data)
            except Exception:
                self._tm._requeue_emissions(batch[i:])
                raise

    def _emit_supervisor(self, event_type: str, *, pod_id: str, **fields: object) -> None:
        """Emit a supervisor.container.* event inline (called from API thread).

        Looks up job_id by pod_id for correlation. Failures are logged but
        not raised — audit emission must not break the container API.
        """
        job_id = next(
            (j.job_id for j in self._tm.state.jobs.values() if j.pod_id == pod_id),
            "",
        )
        data = {"pod_id": pod_id, "job_id": job_id, **fields}
        try:
            self._pasloe.append_event(event_type, data=data)
        except Exception as exc:
            logger.warning(f"Failed to emit {event_type} for pod {pod_id}: {exc}")

    def _write_checkpoint(self, *, fatal: bool = False) -> None:
        assert not self._tm._pending_emissions, "checkpoint must be written with empty emission queue"
        t0 = time.perf_counter()
        try:
            state_dict = self._tm.serialize_state()
            state_json = json.dumps(state_dict)
            duration_ms = int((time.perf_counter() - t0) * 1000)
            size_bytes = len(state_json.encode())
            self._pasloe.append_event(
                EventTypes.TRENNI_CHECKPOINT_WRITTEN,
                data={
                    "cursor": self._tm.state.cursor,
                    "events_seen": self._tm._events_seen,
                    "state_json": state_json,
                    "size_bytes": size_bytes,
                    "duration_ms": duration_ms,
                },
            )
            logger.info(f"Checkpoint written: size={size_bytes}B duration={duration_ms}ms")
        except Exception as exc:
            if fatal:
                raise
            logger.warning(f"Checkpoint write failed: {exc}")
            try:
                self._pasloe.append_event(
                    EventTypes.TRENNI_CHECKPOINT_FAILED,
                    data={
                        "reason": str(exc),
                        "retry_at": time.time()
                        + self._settings.checkpoint_interval_seconds,
                    },
                )
            except Exception:
                pass

    def _backfill(self) -> None:
        """Check for pods that exited without a proper terminal event."""
        now = time.monotonic()
        window = self._settings.supervisor_backfill_seconds
        pending = self._tm.pending_backfill_jobs(now, window)
        for job_id, _pod_id, exit_code in pending:
            job_events = self._pasloe.query_job_events(job_id)
            event_types = {e.get("event_type", "") for e in job_events}
            self._tm.handle_backfill_result(job_id, event_types, exit_code)
            self._drain()

    # ------------------------------------------------------------------
    # Bundle environment loading — I/O responsibility of ControlPlane
    # ------------------------------------------------------------------

    def _all_known_bundle_urls(self) -> set[str]:
        """Collect unique bundle-url/ref keys from all tasks in state."""
        urls: set[str] = set()
        for task in self._tm.state.tasks.values():
            if task.bundle_url:
                urls.add(self._tm._bundle_env_key(task.bundle_url, task.bundle_ref))
        return urls

    def _preload_trigger_bundle_envs(self, events: list[dict]) -> None:
        """Scan incoming trigger events for new bundle_urls and pre-load them.

        Runs before process_events so Orchestrator sees bundle defaults on
        the first trigger for a given bundle_url. Each clone blocks tick
        up to 5s (see _load_single_bundle_env timeout).
        """
        seen: set[str] = set()
        for e in events:
            if e.get("type") != "trigger.manual.received":
                continue
            data = e.get("data") or {}
            bundle_url = data.get("bundle_url") or ""
            bundle_ref = data.get("bundle_ref") or data.get("bundle_sha") or ""
            if not bundle_url:
                continue
            key = self._tm._bundle_env_key(bundle_url, bundle_ref)
            if key in seen:
                continue
            seen.add(key)
            if key in self._tm._bundle_env_overrides:
                continue
            self._load_single_bundle_env(bundle_url, bundle_ref=bundle_ref)
            self._tm.mark_bundle_env_loaded(bundle_url, bundle_ref)

    def _load_pending_bundle_envs(self) -> None:
        """Drain Orchestrator's pending bundle_env set and load each via git."""
        pending = self._tm.pending_bundle_envs()
        for key in pending:
            bundle_url, bundle_ref = self._tm.split_bundle_env_key(key)
            self._load_single_bundle_env(bundle_url, bundle_ref=bundle_ref)
            self._tm.mark_bundle_env_loaded(bundle_url, bundle_ref)

    def _load_single_bundle_env(self, bundle_url: str, *, bundle_ref: str = "") -> None:
        """Clone bundle.yaml from git, extract task_environment, register it.

        Non-fatal: failures logged but don't raise. Short timeout (5s) to
        avoid blocking the tick loop. After success, Orchestrator can use
        the env as defaults for future triggers.

        NOTE: This clones from an arbitrary bundle_url supplied by the trigger.
        In production, event sources are trusted (own Pasloe), so the attack
        surface is limited. The clone runs in a temp dir that is cleaned up.
        If the process crashes during clone, orphan temp dirs may remain in /tmp
        (non-critical; OS periodic cleanup handles this).
        """
        import os
        import shutil
        import subprocess
        import tempfile
        import yaml

        logger.debug(f"Loading bundle env from {bundle_url} ref={bundle_ref or 'main'}")
        tmpdir: str | None = None
        try:
            tmpdir = tempfile.mkdtemp(prefix="yoitsu-bundle-")
            clone_args = ["git", "clone", "--quiet", bundle_url, tmpdir]
            if not bundle_ref:
                clone_args = ["git", "clone", "--depth", "1", "--quiet", bundle_url, tmpdir]
            result = subprocess.run(
                clone_args,
                capture_output=True, text=True, timeout=5,
            )
            if result.returncode != 0:
                logger.warning(f"git clone failed for {bundle_url}: {result.stderr.strip()}")
                return

            if bundle_ref:
                checkout = subprocess.run(
                    ["git", "checkout", "--quiet", bundle_ref],
                    cwd=tmpdir,
                    capture_output=True, text=True, timeout=5,
                )
                if checkout.returncode != 0:
                    logger.warning(
                        f"git checkout {bundle_ref} failed for {bundle_url}: "
                        f"{checkout.stderr.strip()}"
                    )
                    return

            bundle_yaml_path = os.path.join(tmpdir, "bundle.yaml")
            if not os.path.isfile(bundle_yaml_path):
                logger.debug(f"No bundle.yaml in {bundle_url}")
                return

            with open(bundle_yaml_path) as f:
                bundle = yaml.safe_load(f) or {}

            task_env = bundle.get("task_environment")
            scheduling = bundle.get("scheduling")
            if isinstance(task_env, dict) and task_env:
                self._tm.register_bundle_env(
                    bundle_url,
                    task_env,
                    bundle_ref=bundle_ref,
                    scheduling=scheduling if isinstance(scheduling, dict) else None,
                )
                logger.info(
                    f"Registered task_environment from {bundle_url}@{bundle_ref or 'main'}: "
                    f"keys={list(task_env.keys())}"
                )
            else:
                logger.debug(f"No task_environment section in {bundle_url}/bundle.yaml")
                if isinstance(scheduling, dict) and scheduling:
                    self._tm.register_bundle_env(
                        bundle_url,
                        {},
                        bundle_ref=bundle_ref,
                        scheduling=scheduling,
                    )
        except subprocess.TimeoutExpired:
            logger.warning(f"git clone timeout (5s) for {bundle_url}")
        except Exception as exc:
            logger.warning(f"Failed to load bundle env from {bundle_url}: {exc}")
        finally:
            if tmpdir:
                shutil.rmtree(tmpdir, ignore_errors=True)
