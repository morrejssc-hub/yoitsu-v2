"""Regression tests for codex-review P1 fixes."""
from types import SimpleNamespace

from trenni.orchestrator import Orchestrator
from trenni.state import apply, TrenniState


# ---------------------------------------------------------------------------
# P1: trigger event data carries default_exit_role through apply() + _handle_trigger
# ---------------------------------------------------------------------------

class _FakeSupervisor:
    pass


def _settings():
    return SimpleNamespace(
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
    )


def test_trigger_event_sets_custom_exit_role_via_apply() -> None:
    """apply() must capture default_exit_role from trigger event data."""
    state = TrenniState()
    event = {
        "id": "evt-1",
        "type": "trigger.manual.received",
        "ts": "2026-01-01T00:00:00+00:00",
        "data": {
            "task_id": "t1",
            "goal": "do work",
            "bundle_url": "git@example.com/bundle.git",
            "role": "planner",
            "default_exit_role": "verifier",
        },
    }
    apply(state, event)

    assert state.tasks["t1"].default_exit_role == "verifier"


def test_trigger_without_exit_role_defaults_to_trigger_role_via_apply() -> None:
    """When trigger omits default_exit_role, the trigger role is used as exit role."""
    state = TrenniState()
    event = {
        "id": "evt-1",
        "type": "trigger.external.received",
        "ts": "2026-01-01T00:00:00+00:00",
        "data": {
            "task_id": "t1",
            "goal": "do work",
            "bundle_url": "git@example.com/bundle.git",
            "role": "worker",
        },
    }
    apply(state, event)

    assert state.tasks["t1"].default_exit_role == "worker"


def test_handle_trigger_emits_exit_role_from_event_data() -> None:
    """_handle_trigger must read default_exit_role from trigger data,
    not from the dataclass default on the TaskState."""
    orch = Orchestrator(_settings(), _FakeSupervisor())

    # Simulate a trigger that carries a custom exit role
    orch._handle_trigger({
        "id": "evt-trigger",
        "type": "trigger.manual.received",
        "task_id": "t-custom",
        "goal": "do work",
        "bundle_url": "git@example.com/bundle.git",
        "role": "worker",
        "default_exit_role": "verifier",
    })

    emissions = orch.drain_emissions()
    assert len(emissions) == 1
    etype, data = emissions[0]
    assert etype == "orchestrator.task.created"
    assert data["default_exit_role"] == "verifier"



