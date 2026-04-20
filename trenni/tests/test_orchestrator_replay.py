from types import SimpleNamespace

from trenni.orchestrator import Orchestrator
from trenni.state import TaskState


class _FakeSupervisor:
    pass


def _settings():
    return SimpleNamespace(
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
    )


def test_rebuild_state_preserves_root_job_identity() -> None:
    sup = Orchestrator(_settings(), _FakeSupervisor())

    events = [
        {
            "id": "evt-trigger",
            "type": "trigger.manual.received",
            "ts": "2026-01-01T00:00:00+00:00",
            "data": {
                "task_id": "task-1",
                "goal": "do work",
                "bundle_url": "git@example.com/bundle.git",
                "role": "worker",
            },
        },
        {
            "id": "evt-task-created",
            "type": "orchestrator.task.created",
            "ts": "2026-01-01T00:00:00+00:00",
            "data": {
                "task_id": "task-1",
                "goal": "do work",
                "bundle": "git@example.com/bundle.git",
                "trigger": "manual",
            },
        },
        {
            "id": "evt-launched",
            "type": "supervisor.job.launched",
            "ts": "2026-01-01T00:00:01+00:00",
            "data": {
                "job_id": Orchestrator._stable_id("job", "root", "task-1", "worker"),
                "task_id": "task-1",
                "pod_id": "yoitsu-job-1",
                "role": "worker",
            },
        },
        {
            "id": "evt-agent-done",
            "type": "agent.job.completed",
            "ts": "2026-01-01T00:00:02+00:00",
            "data": {
                "job_id": Orchestrator._stable_id("job", "root", "task-1", "worker"),
                "task_id": "task-1",
            },
        },
        {
            "id": "evt-runtime-done",
            "type": "coordinator.job.completed",
            "ts": "2026-01-01T00:00:03+00:00",
            "data": {
                "job_id": Orchestrator._stable_id("job", "root", "task-1", "worker"),
                "task_id": "task-1",
            },
        },
    ]

    sup.replay(events)

    # Replay must not queue any emissions
    assert sup.drain_emissions() == []

    job_id = Orchestrator._stable_id("job", "root", "task-1", "worker")
    assert list(sup.state.jobs) == [job_id]
    assert sup.state.jobs[job_id].status == "completed"
    assert sup.state.jobs[job_id].pod_id == "yoitsu-job-1"
    assert sup.state.tasks["task-1"].jobs == [job_id]

    # task.created was in the event log — must be tracked as already emitted
    assert "task-1" in sup._emitted_task_events


def test_replay_does_not_add_to_emitted_when_task_created_missing() -> None:
    """If orchestrator.task.created is missing from the log (crash window),
    replay must NOT mark the task as emitted so emit_pending_task_creations()
    can recover it."""
    sup = Orchestrator(_settings(), _FakeSupervisor())

    # Only the trigger — orchestrator.task.created was never persisted
    events = [
        {
            "id": "evt-trigger",
            "type": "trigger.manual.received",
            "ts": "2026-01-01T00:00:00+00:00",
            "data": {
                "task_id": "task-missing",
                "goal": "do work",
                "bundle_url": "git@example.com/bundle.git",
                "role": "worker",
            },
        },
    ]
    sup.replay(events)

    assert sup.drain_emissions() == []
    assert "task-missing" not in sup._emitted_task_events

    # emit_pending_task_creations should queue the recovery event
    sup.emit_pending_task_creations()
    emissions = sup.drain_emissions()
    assert len(emissions) == 1
    etype, data = emissions[0]
    assert etype == "orchestrator.task.created"
    assert data["task_id"] == "task-missing"
    assert data["trigger"] == "recovery"
    assert "task-missing" in sup._emitted_task_events


def test_requeue_emissions_preserves_order_on_partial_drain() -> None:
    """_requeue_emissions must restore unsent events at the front of the queue."""
    sup = Orchestrator(_settings(), _FakeSupervisor())
    sup.state.tasks["t1"] = TaskState(task_id="t1", goal="a", bundle_url="x")
    sup.state.tasks["t2"] = TaskState(task_id="t2", goal="b", bundle_url="x")

    # Manually queue two emissions
    sup._emit("orchestrator.task.created", {"task_id": "t1"})
    sup._emit("orchestrator.task.created", {"task_id": "t2"})

    # Simulate partial drain: first event succeeds, second fails → requeue second
    batch = sup.drain_emissions()
    assert len(batch) == 2
    # "send" first successfully, fail on second → requeue remainder
    sup._requeue_emissions(batch[1:])

    remaining = sup.drain_emissions()
    assert len(remaining) == 1
    assert remaining[0][1]["task_id"] == "t2"


def test_replay_ignores_checkpoint_events() -> None:
    """trenni.checkpoint.written events must not affect task/job state during replay."""
    sup = Orchestrator(_settings(), _FakeSupervisor())
    events = [
        {
            "id": "evt-ckpt",
            "type": "trenni.checkpoint.written",
            "ts": "2026-01-01T00:00:00+00:00",
            "data": {
                "cursor": "abc|123",
                "events_seen": 5,
                "state_json": "{}",
                "size_bytes": 2,
                "duration_ms": 1,
            },
        },
    ]
    sup.replay(events)
    assert sup.drain_emissions() == []
    assert sup.state.tasks == {}
    assert sup.state.jobs == {}
