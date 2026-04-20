"""Regression tests for codex-review P1 and P2-b fixes."""
import time
from types import SimpleNamespace

from trenni.orchestrator import Orchestrator
from trenni.state import (
    apply,
    TrenniState,
    TaskState,
    JobState,
    add_job_to_state,
)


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


# ---------------------------------------------------------------------------
# P2-b: _handle_task_requested with missing parent_job
# ---------------------------------------------------------------------------

def test_task_requested_missing_parent_job_does_not_crash() -> None:
    """When parent_job is None, _handle_task_requested should log and return."""
    orch = Orchestrator(_settings(), _FakeSupervisor())

    # No jobs in state → parent_job will be None
    orch._handle_task_requested({
        "id": "evt-spawn",
        "job_id": "nonexistent-parent",
        "tasks": [{"goal": "child", "role": "worker", "bundle_url": "git@x/b.git"}],
    })

    # No crash, no emissions, no new tasks
    assert orch.drain_emissions() == []
    assert orch.state.tasks == {}


def test_task_requested_uses_own_role_as_exit_role() -> None:
    """Spawned task uses its own role as exit role (not the parent's exit role)."""
    orch = Orchestrator(_settings(), _FakeSupervisor())
    orch.state.tasks["t-parent"] = TaskState(
        task_id="t-parent", goal="parent", bundle_url="git@x/b.git",
        default_exit_role="verifier",
    )
    add_job_to_state(
        orch.state,
        job_id="j-parent",
        task_id="t-parent",
        role="worker",
        bundle_url="git@x/b.git",
        target_repo="git@x/t.git",
        goal="parent",
    )

    orch._handle_task_requested({
        "id": "evt-spawn",
        "job_id": "j-parent",
        "tasks": [{"goal": "child", "role": "worker", "bundle_url": "git@x/b.git"}],
    })

    emissions = orch.drain_emissions()
    assert len(emissions) == 1
    _, data = emissions[0]
    # Exit role is the spawned task's own role, not inherited from parent
    assert data["default_exit_role"] == "worker"
    child_task_id = next(tid for tid in orch.state.tasks if tid != "t-parent")
    assert orch.state.tasks[child_task_id].default_exit_role == "worker"


def test_task_requested_explicit_exit_role_overrides_role() -> None:
    """Spawned task can specify exit_role explicitly in task spec."""
    orch = Orchestrator(_settings(), _FakeSupervisor())
    orch.state.tasks["t-parent"] = TaskState(
        task_id="t-parent", goal="parent", bundle_url="git@x/b.git",
        default_exit_role="verifier",
    )
    add_job_to_state(
        orch.state,
        job_id="j-parent",
        task_id="t-parent",
        role="worker",
        bundle_url="git@x/b.git",
        target_repo="git@x/t.git",
        goal="parent",
    )

    orch._handle_task_requested({
        "id": "evt-spawn2",
        "job_id": "j-parent",
        "tasks": [{"goal": "child", "role": "worker", "bundle_url": "git@x/child.git", "exit_role": "reviewer"}],
    })

    emissions = orch.drain_emissions()
    assert len(emissions) == 1
    _, data = emissions[0]
    assert data["default_exit_role"] == "reviewer"
    child_task_id = next(tid for tid in orch.state.tasks if tid != "t-parent")
    assert orch.state.tasks[child_task_id].default_exit_role == "reviewer"
