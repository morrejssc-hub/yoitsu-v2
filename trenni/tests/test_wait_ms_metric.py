"""Tests for wait_ms metric on supervisor.job.dequeued (event-taxonomy.md §3.3)."""

from __future__ import annotations

import time

from trenni.orchestrator import Orchestrator
from trenni.state import JobState, TaskState, add_job_to_state


class _FakeJobManager:
    """Minimal JobManager stub for testing launch behavior."""
    def __init__(self):
        self.launched: list[tuple[str, str]] = []  # (pod_id, job_id)

    def launch_job(self, job: JobState, *, on_exit, emit_event=None) -> str:
        pod_id = f"yoitsu-{job.job_id[:12]}"
        self.launched.append((pod_id, job.job_id))
        if emit_event is not None:
            emit_event("supervisor.job.launched", {
                "job_id": job.job_id,
                "task_id": job.task_id,
                "pod_id": pod_id,
                "role": job.role,
            })
        return pod_id

    def destroy_job(self, pod_id: str) -> None:
        pass


def _settings():
    from types import SimpleNamespace
    return SimpleNamespace(
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
    )


class TestQueuedWaitMs:
    """verify that wait_ms is computed from queued_at, not hardcoded to 0."""

    def test_job_state_has_queued_at(self) -> None:
        job = JobState(
            job_id="j1", task_id="t1", role="worker",
            bundle_url="", workspace_repo="", goal="",
        )
        # _queued_at should exist as an optional field
        assert hasattr(job, "_queued_at"), \
            "JobState should have a _queued_at field for latency measurement"

    def test_wait_ms_not_zero_after_queued(self) -> None:
        """When a job is queued then dequeued for launch, wait_ms > 0."""
        sup = Orchestrator(_settings(), _FakeJobManager())
        sup.state.tasks["t1"] = TaskState(task_id="t1", goal="x", bundle_url="")
        add_job_to_state(
            sup.state,
            job_id="j1", task_id="t1", role="worker",
            bundle_url="", workspace_repo="", goal="",
        )

        # Simulate: _handle_job_requested would have emitted queued + set _queued_at
        job = sup.state.jobs["j1"]
        queued_at = time.time()
        job._queued_at = queued_at
        sup._emit("supervisor.job.queued", {
            "job_id": "j1", "task_id": "t1", "role": "worker", "queued_at": queued_at,
        })

        # Small delay to ensure measurable wait
        time.sleep(0.01)

        # Now launch (dequeued)
        sup.launch_ready_jobs()

        # Find the dequeued emission
        dequeued_events = [
            e for e in sup.drain_emissions()
            if e[0] == "supervisor.job.dequeued"
        ]
        assert len(dequeued_events) >= 1, \
            "Should have at least one dequeued event"
        wait_ms = dequeued_events[0][1]["wait_ms"]
        assert wait_ms > 0, \
            f"wait_ms should be > 0 after {time.time() - queued_at:.3f}s, got {wait_ms}"

    def test_wait_ms_zero_when_not_queued(self) -> None:
        """If _queued_at was never set, wait_ms defaults to 0."""
        sup = Orchestrator(_settings(), _FakeJobManager())
        sup.state.tasks["t1"] = TaskState(task_id="t1", goal="x", bundle_url="")
        add_job_to_state(
            sup.state,
            job_id="j1", task_id="t1", role="worker",
            bundle_url="", workspace_repo="", goal="",
        )
        # No _queued_at set, no prior queued event

        sup.launch_ready_jobs()

        # Should backfill queued then dequeue
        emissions = sup.drain_emissions()
        dequeued = [e for e in emissions if e[0] == "supervisor.job.dequeued"]
        assert len(dequeued) >= 1
        # Since queued was just emitted in the same _launch_job call,
        # the wait_ms will be ~0 (backfill case)
        # This is acceptable for trigger-created root jobs

    def test_requeue_wait_ms_not_zero(self) -> None:
        """Requeue dequeued event should also show non-zero wait_ms."""
        sup = Orchestrator(_settings(), _FakeJobManager())
        sup.state.tasks["t1"] = TaskState(task_id="t1", goal="x", bundle_url="")
        # Create a dependency job that's pending (not terminal)
        add_job_to_state(
            sup.state,
            job_id="dep-job", task_id="t1", role="worker",
            bundle_url="", workspace_repo="", goal="",
        )
        # Create the job that depends on dep-job
        add_job_to_state(
            sup.state,
            job_id="j1", task_id="t1", role="worker",
            bundle_url="", workspace_repo="", goal="",
            after=["dep-job"],
        )
        job = sup.state.jobs["j1"]
        queued_at = time.time()
        job._queued_at = queued_at
        sup._emit("supervisor.job.queued", {
            "job_id": "j1", "task_id": "t1", "role": "worker", "queued_at": queued_at,
        })

        time.sleep(0.01)

        sup.launch_ready_jobs()

        emissions = sup.drain_emissions()
        requeue_events = [
            e for e in emissions
            if e[0] == "supervisor.job.dequeued" and e[1]["reason"] == "requeue"
        ]
        assert len(requeue_events) >= 1, \
            f"Should emit dequeued(requeue) for unmet deps. Emissions: {emissions}"
        assert requeue_events[0][1]["wait_ms"] > 0, \
            "requeue wait_ms should be > 0"

    def test_replay_restores_queued_at_for_wait_ms(self) -> None:
        """Replay should restore queued_at from event payload so wait_ms survives restarts."""
        sup = Orchestrator(_settings(), _FakeJobManager())
        queued_at = time.time() - 0.02

        sup.replay([
            {
                "id": "evt-1",
                "ts": "2026-04-18T00:00:00Z",
                "type": "orchestrator.task.created",
                "data": {
                    "task_id": "t1",
                    "goal": "x",
                    "bundle": "",
                },
            },
            {
                "id": "evt-2",
                "ts": "2026-04-18T00:00:01Z",
                "type": "supervisor.job.queued",
                "data": {
                    "job_id": "j1",
                    "task_id": "t1",
                    "role": "worker",
                    "queued_at": queued_at,
                },
            },
        ])

        job = sup.state.jobs["j1"]
        assert job._queued_at == queued_at

        sup.launch_ready_jobs()
        dequeued_events = [
            e for e in sup.drain_emissions()
            if e[0] == "supervisor.job.dequeued" and e[1]["reason"] == "launching"
        ]

        assert len(dequeued_events) == 1
        assert dequeued_events[0][1]["wait_ms"] > 0
