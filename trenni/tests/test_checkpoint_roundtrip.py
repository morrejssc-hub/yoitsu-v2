"""Verify serialize_state / deserialize_state round-trip."""
from types import SimpleNamespace

from trenni.orchestrator import Orchestrator


class _FakeSupervisor:
    pass


def _settings():
    return SimpleNamespace(
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
    )


_EVENTS = [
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
        },
    },
    {
        "id": "evt-launched",
        "type": "supervisor.job.launched",
        "ts": "2026-01-01T00:00:01+00:00",
        "data": {
            "job_id": Orchestrator._stable_id("job", "root", "task-1", "worker"),
            "task_id": "task-1",
            "pod_id": "pod-abc",
            "role": "worker",
        },
    },
]


def test_serialize_deserialize_roundtrip() -> None:
    """State after deserialize + incremental replay matches full replay."""
    job_id = Orchestrator._stable_id("job", "root", "task-1", "worker")

    # Build reference state via full replay
    ref = Orchestrator(_settings(), _FakeSupervisor())
    ref.replay(_EVENTS)
    ref.drain_emissions()

    # Checkpoint: serialize after first 2 events
    ckpt_src = Orchestrator(_settings(), _FakeSupervisor())
    ckpt_src.replay(_EVENTS[:2])
    ckpt_src.drain_emissions()
    snapshot = ckpt_src.serialize_state()

    # Restore from checkpoint + replay remaining events
    restored = Orchestrator(_settings(), _FakeSupervisor())
    restored.deserialize_state(snapshot)
    restored.replay(_EVENTS[2:])
    restored.drain_emissions()

    # State must match reference
    assert restored.state.tasks.keys() == ref.state.tasks.keys()
    assert restored.state.jobs.keys() == ref.state.jobs.keys()
    assert restored.state.jobs[job_id].status == ref.state.jobs[job_id].status
    assert restored.state.jobs[job_id].pod_id == ref.state.jobs[job_id].pod_id
    assert restored._emitted_task_events == ref._emitted_task_events
    assert restored.state.cursor == ref.state.cursor


def test_serialize_includes_seen_events() -> None:
    """_seen_events must survive the round-trip (needed for 3-layer terminal synthesis)."""
    job_id = Orchestrator._stable_id("job", "root", "task-1", "worker")

    events_with_terminal = _EVENTS + [
        {
            "id": "evt-coord-done",
            "type": "coordinator.job.completed",
            "ts": "2026-01-01T00:00:02+00:00",
            "data": {"job_id": job_id, "task_id": "task-1"},
        },
    ]

    src = Orchestrator(_settings(), _FakeSupervisor())
    src.replay(events_with_terminal)
    src.drain_emissions()

    snapshot = src.serialize_state()
    restored = Orchestrator(_settings(), _FakeSupervisor())
    restored.deserialize_state(snapshot)

    assert "coordinator.job.completed" in restored.state.jobs[job_id]._seen_events


def test_deserialize_empty_is_safe() -> None:
    """deserialize_state({}) resets to empty state without raising."""
    orch = Orchestrator(_settings(), _FakeSupervisor())
    orch.replay(_EVENTS)
    orch.deserialize_state({})
    assert orch.state.tasks == {}
    assert orch.state.jobs == {}
    assert orch._emitted_task_events == set()
