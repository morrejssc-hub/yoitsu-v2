"""Regression tests for codex-review P1 fixes."""
from types import SimpleNamespace

from trenni.orchestrator import Orchestrator
from trenni.state import TaskState, apply, add_job_to_state, TrenniState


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


def test_handle_trigger_without_exit_role_uses_role_without_fetching_live_bundle(monkeypatch) -> None:
    """Trigger handling must not read live bundle.yaml from a moving branch."""
    import urllib.request

    def fail_fetch(*args, **kwargs):
        raise AssertionError("trigger handling must not fetch live bundle.yaml")

    monkeypatch.setattr(urllib.request, "urlopen", fail_fetch)
    orch = Orchestrator(_settings(), _FakeSupervisor())

    orch._handle_trigger({
        "id": "evt-trigger",
        "type": "trigger.manual.received",
        "data": {
            "task_id": "t-custom",
            "goal": "do work",
            "bundle_url": "https://github.com/example/factorio-bundle.git",
            "role": "worker",
        },
    })

    emissions = orch.drain_emissions()
    assert emissions[0][1]["default_exit_role"] == "worker"


def test_observation_threshold_uses_event_config_snapshot(monkeypatch) -> None:
    """Observation scheduling config must come from the analyzer event snapshot."""
    import urllib.request

    def fail_fetch(*args, **kwargs):
        raise AssertionError("observation threshold must not fetch live bundle.yaml")

    monkeypatch.setattr(urllib.request, "urlopen", fail_fetch)
    orch = Orchestrator(_settings(), _FakeSupervisor())
    bundle_url = "https://github.com/example/factorio-bundle.git"
    orch.state.tasks["t1"] = TaskState(task_id="t1", goal="g", bundle_url=bundle_url)
    add_job_to_state(
        orch.state,
        job_id="j1",
        task_id="t1",
        role="worker",
        bundle_url=bundle_url,
        workspace_repo=bundle_url,
        goal="g",
    )
    orch.state.bundle_observations[bundle_url] = 2
    spawned: list[str] = []
    monkeypatch.setattr(orch, "_spawn_review_task", lambda url: spawned.append(url))

    orch._check_observation_threshold({
        "job_id": "j1",
        "bundle_sha": "abc123",
        "observation_config": {
            "accumulate": 2,
            "cooldown_minutes": 0,
        },
    })

    assert spawned == [bundle_url]
    assert orch._bundle_observation_config[f"{bundle_url}@abc123"] == {
        "accumulate": 2,
        "cooldown_seconds": 0,
    }


def test_audit_run_observation_does_not_trigger_threshold(monkeypatch) -> None:
    orch = Orchestrator(_settings(), _FakeSupervisor())
    bundle_url = "https://github.com/example/factorio-bundle.git"
    orch.state.tasks["t1"] = TaskState(task_id="t1", goal="g", bundle_url=bundle_url)
    add_job_to_state(
        orch.state,
        job_id="j1",
        task_id="t1",
        role="worker",
        bundle_url=bundle_url,
        workspace_repo=bundle_url,
        goal="g",
    )
    orch.state.bundle_observations[bundle_url] = 2
    spawned: list[str] = []
    monkeypatch.setattr(orch, "_spawn_review_task", lambda url: spawned.append(url))

    orch.process_events([{
        "id": "evt-audit-observation",
        "type": "coordinator.analyzer.result",
        "ts": "2026-01-01T00:00:00+00:00",
        "data": {
            "job_id": "j1",
            "audit_run": True,
            "observation_config": {"accumulate": 2, "cooldown_minutes": 0},
        },
    }])

    assert spawned == []
    assert orch.state.bundle_observations[bundle_url] == 2

