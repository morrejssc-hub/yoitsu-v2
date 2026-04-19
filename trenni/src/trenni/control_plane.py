"""Trenni ControlPlane: outermost layer owning all Pasloe and external I/O.

Orchestrates Orchestrator by feeding it events, draining its emission queue,
and writing to Pasloe. Orchestrator never imports or calls Pasloe directly.
"""

from __future__ import annotations

import time

from loguru import logger

from yoitsu_contracts.client import PasloeClient

from trenni.settings import TrenniSettings
from trenni.orchestrator import Orchestrator


class ControlPlane:
    def __init__(self, settings: TrenniSettings, orchestrator: Orchestrator) -> None:
        self._settings = settings
        self._pasloe = PasloeClient(settings.pasloe_url, source_id="trenni")
        self._tm = orchestrator

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def rebuild_state(self) -> None:
        """Full replay from the beginning of the event log (crash recovery).

        Feeds historical events to Orchestrator.replay() in batches.
        Orchestrator suppresses all emissions during replay.
        """
        logger.info("Rebuilding state from event log…")
        cursor = None
        total = 0
        while True:
            events, cursor = self._pasloe.poll_events(cursor=cursor, limit=500)
            self._tm.replay(events)
            total += len(events)
            if not cursor:
                break
        state = self._tm.state
        logger.info(
            f"State rebuilt: {len(state.tasks)} tasks, "
            f"{len(state.jobs)} jobs, {total} events replayed"
        )
        # Re-emit any task.created events lost in a crash between trigger
        # consumption and the preceding Pasloe write.
        self._tm.emit_pending_task_creations()
        self._drain()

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
            "supervisor.container_started",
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
                "supervisor.container_stopped",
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

    def run(self) -> None:
        """Main event loop. Blocks forever."""
        self.rebuild_state()
        self._pasloe.register_source(metadata={"component": "trenni"})
        logger.info("Trenni ControlPlane running")

        while True:
            try:
                self._tick()
            except Exception as exc:
                logger.error(f"ControlPlane tick error: {exc}")
            time.sleep(self._settings.poll_interval_seconds)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _tick(self) -> None:
        # Poll new events from Pasloe, process them in Orchestrator
        events, _ = self._pasloe.poll_events(cursor=self._tm.state.cursor)
        self._tm.process_events(events)
        self._drain()

        # Launch any jobs Orchestrator decided to start
        self._tm.launch_ready_jobs()
        self._drain()

        # Backfill: query Pasloe for late-arriving terminal events
        self._backfill()

        # Emit task-level terminal events
        self._tm.emit_pending_task_terminals()
        self._drain()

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
        """Emit a supervisor.container_* event inline (called from API thread).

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
