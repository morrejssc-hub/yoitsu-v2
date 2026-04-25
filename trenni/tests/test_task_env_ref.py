"""Tests for task_env_ref: trigger payload, bundle.yaml merge, state persistence,
checkpoint roundtrip, and recovery emission."""

from __future__ import annotations

import time

from trenni.orchestrator import Orchestrator
from trenni.settings import TrenniSettings
from trenni.state import TrenniState, apply


def _make_orchestrator() -> Orchestrator:
    class FakeSupervisor:
        def launch_job(self, job, on_exit=None, emit_event=None):
            return f"yoitsu-{job.job_id[:12]}"

    settings = TrenniSettings(
        pasloe_url="http://localhost:8080",
        coordinator_image="test:latest",
        agent_image="test:latest",
    )
    return Orchestrator(settings, FakeSupervisor())


# ---------------------------------------------------------------------------
# Phase 1+2: trigger payload task_env → task_env_ref in emitted event
# ---------------------------------------------------------------------------

def test_trigger_task_env_emitted_in_task_created():
    """When trigger carries task_env, orchestrator.task.created includes task_env_ref."""
    orch = _make_orchestrator()
    event = {
        "type": "trigger.manual.received",
        "id": "evt-001",
        "ts": "2026-04-23T10:00:00Z",
        "data": {
            "task_id": "task-1",
            "goal": "test goal",
            "bundle_url": "https://github.com/org/bundle",
            "role": "worker",
            "task_env": {
                "save_ref": {
                    "uri": "s3://yoitsu/saves/baseline.zip",
                    "digest": "sha256:ab12",
                    "size": 1024,
                },
                "factorio_version": "1.1.110",
                "case_id": "bootstrap-smoke",
            },
        },
    }
    orch.process_events([event])
    emissions = orch.drain_emissions()

    task_created = [e for e in emissions if e[0] == "orchestrator.task.created"]
    assert len(task_created) == 1
    data = task_created[0][1]
    assert "task_env_ref" in data
    assert data["task_env_ref"]["save_ref"]["uri"] == "s3://yoitsu/saves/baseline.zip"
    assert data["task_env_ref"]["factorio_version"] == "1.1.110"
    assert data["task_env_ref"]["case_id"] == "bootstrap-smoke"


def test_trigger_task_env_preserves_audit_run_flag():
    orch = _make_orchestrator()
    event = {
        "type": "trigger.manual.received",
        "id": "evt-audit",
        "ts": "2026-04-23T10:00:00Z",
        "data": {
            "task_id": "task-audit",
            "goal": "audit goal",
            "bundle_url": "https://github.com/org/bundle",
            "role": "worker",
            "task_env": {"audit_run": True, "case_id": "bootstrap-base"},
        },
    }

    orch.process_events([event])
    task_created = [e for e in orch.drain_emissions() if e[0] == "orchestrator.task.created"]

    assert task_created[0][1]["task_env_ref"]["audit_run"] is True


def test_bundle_ref_emitted_and_copied_to_root_job():
    orch = _make_orchestrator()
    event = {
        "type": "trigger.manual.received",
        "id": "evt-ref",
        "ts": "2026-04-23T10:00:00Z",
        "data": {
            "task_id": "task-ref",
            "goal": "test bundle ref",
            "bundle_url": "https://github.com/org/bundle",
            "bundle_ref": "abc123def",
            "role": "worker",
            "task_env": {"factorio_version": "1.1.110"},
        },
    }

    orch.process_events([event])
    emissions = orch.drain_emissions()

    task_created = [e for e in emissions if e[0] == "orchestrator.task.created"]
    assert task_created[0][1]["bundle_ref"] == "abc123def"
    task = orch.state.tasks["task-ref"]
    job = orch.state.jobs[Orchestrator._stable_id("job", "root", "task-ref", "worker")]
    assert task.bundle_ref == "abc123def"
    assert job.bundle_ref == "abc123def"
    assert job.task_env_ref == {"factorio_version": "1.1.110"}


def test_bundle_env_key_includes_bundle_ref():
    orch = _make_orchestrator()
    orch.register_bundle_env(
        "https://github.com/org/bundle",
        {"factorio_version": "1.1.110"},
        bundle_ref="abc123",
    )

    merged = orch._merge_task_env(
        orch._bundle_env_overrides[orch._bundle_env_key("https://github.com/org/bundle", "abc123")],
        None,
    )

    assert merged["factorio_version"] == "1.1.110"


def test_bundle_env_key_does_not_split_ssh_url_without_ref():
    orch = _make_orchestrator()
    assert orch.split_bundle_env_key("git@github.com:org/bundle.git") == (
        "git@github.com:org/bundle.git",
        "",
    )


def test_trigger_task_env_overrides_bundle_env():
    """Trigger task_env fields override bundle task_environment fields."""
    orch = _make_orchestrator()
    # Register bundle defaults
    orch.register_bundle_env("https://github.com/org/bundle", {
        "factorio_version": "1.0.0",
        "scenario": "default",
        "save": {"uri": "file:///old", "digest": "sha256:old", "size": 0},
    })
    event = {
        "type": "trigger.manual.received",
        "id": "evt-002",
        "ts": "2026-04-23T10:00:00Z",
        "data": {
            "task_id": "task-2",
            "goal": "override test",
            "bundle_url": "https://github.com/org/bundle",
            "role": "worker",
            "task_env": {
                "factorio_version": "1.1.110",  # overrides bundle
                # scenario not in trigger → keep bundle default
                # save not in trigger → keep bundle default
            },
        },
    }
    orch.process_events([event])
    emissions = orch.drain_emissions()

    task_created = [e for e in emissions if e[0] == "orchestrator.task.created"]
    assert len(task_created) == 1
    ref = task_created[0][1]["task_env_ref"]
    assert ref["factorio_version"] == "1.1.110"  # overridden
    assert ref["scenario"] == "default"           # from bundle
    assert ref["save_ref"]["uri"] == "file:///old"  # from bundle


def test_no_task_env_when_neither_trigger_nor_bundle():
    """When trigger has no task_env and bundle has no task_environment,
    task_env_ref is not emitted."""
    orch = _make_orchestrator()
    event = {
        "type": "trigger.manual.received",
        "id": "evt-003",
        "ts": "2026-04-23T10:00:00Z",
        "data": {
            "task_id": "task-3",
            "goal": "no env",
            "bundle_url": "https://github.com/org/bundle",
            "role": "worker",
        },
    }
    orch.process_events([event])
    emissions = orch.drain_emissions()

    task_created = [e for e in emissions if e[0] == "orchestrator.task.created"]
    assert len(task_created) == 1
    assert "task_env_ref" not in task_created[0][1]


# ---------------------------------------------------------------------------
# Phase 4: state.py apply() populates task_env_ref in TaskState
# ---------------------------------------------------------------------------

def test_apply_populates_task_env_ref():
    """state.apply() extracts task_env_ref from orchestrator.task.created."""
    state = TrenniState()
    event = {
        "type": "orchestrator.task.created",
        "id": "evt-004",
        "ts": "2026-04-23T10:00:00Z",
        "data": {
            "task_id": "task-4",
            "goal": "apply test",
            "bundle": "https://github.com/org/bundle",
            "default_exit_role": "evaluator",
            "task_env_ref": {
                "save_ref": {
                    "uri": "s3://test/save.zip",
                    "digest": "sha256:test",
                    "size": 512,
                },
                "factorio_version": "1.1.110",
            },
        },
    }
    apply(state, event)
    task = state.tasks["task-4"]
    assert task.task_env_ref is not None
    assert task.task_env_ref["factorio_version"] == "1.1.110"
    assert task.task_env_ref["save_ref"]["digest"] == "sha256:test"


def test_apply_handles_missing_task_env_ref():
    """Legacy events without task_env_ref work fine (task_env_ref stays None)."""
    state = TrenniState()
    event = {
        "type": "orchestrator.task.created",
        "id": "evt-005",
        "ts": "2026-04-23T10:00:00Z",
        "data": {
            "task_id": "task-5",
            "goal": "legacy",
            "bundle": "https://github.com/org/bundle",
        },
    }
    apply(state, event)
    task = state.tasks["task-5"]
    assert task.task_env_ref is None


# ---------------------------------------------------------------------------
# Phase 4: checkpoint serialize/deserialize roundtrip
# ---------------------------------------------------------------------------

def test_checkpoint_roundtrip_preserves_task_env_ref():
    """Serialize → deserialize preserves task_env_ref."""
    orch = _make_orchestrator()
    event = {
        "type": "trigger.manual.received",
        "id": "evt-006",
        "ts": "2026-04-23T10:00:00Z",
        "data": {
            "task_id": "task-6",
            "goal": "checkpoint",
            "bundle_url": "https://github.com/org/bundle",
            "role": "worker",
            "task_env": {
                "factorio_version": "1.1.110",
                "scenario": "freeplay",
                "map_seed": "12345",
            },
        },
    }
    orch.process_events([event])
    orch.drain_emissions()

    # Serialize
    data = orch.serialize_state()
    assert "task_env_ref" in data["tasks"]["task-6"]
    assert data["tasks"]["task-6"]["task_env_ref"]["scenario"] == "freeplay"

    # Deserialize into new orchestrator
    orch2 = _make_orchestrator()
    orch2.deserialize_state(data)
    task = orch2.state.tasks["task-6"]
    assert task.task_env_ref is not None
    assert task.task_env_ref["factorio_version"] == "1.1.110"
    assert task.task_env_ref["map_seed"] == "12345"


# ---------------------------------------------------------------------------
# Recovery emission includes task_env_ref
# ---------------------------------------------------------------------------

def test_recovery_emits_task_env_ref():
    """emit_pending_task_creations includes task_env_ref for tasks without
    an emitted task.created event."""
    orch = _make_orchestrator()
    # Simulate: state has a task but task.created was never emitted (crash recovery)
    from trenni.state import TaskState
    orch.state.tasks["task-7"] = TaskState(
        task_id="task-7",
        goal="recovery",
        bundle_url="https://github.com/org/bundle",
        task_env_ref={"factorio_version": "1.1.110"},
    )
    # task-7 is NOT in _emitted_task_events → should be re-emitted

    orch.emit_pending_task_creations()
    emissions = orch.drain_emissions()

    recovered = [e for e in emissions if e[0] == "orchestrator.task.created"]
    assert len(recovered) == 1
    assert recovered[0][1]["task_env_ref"]["factorio_version"] == "1.1.110"


# ---------------------------------------------------------------------------
# Bundle env registration and merge
# ---------------------------------------------------------------------------

def test_register_bundle_env_and_merge():
    """register_bundle_env stores bundle defaults; merge combines with trigger."""
    orch = _make_orchestrator()
    orch.register_bundle_env("https://github.com/org/bundle", {
        "factorio_version": "1.1.110",
        "scenario": "freeplay",
        "map_seed": 999,
        "budget": {"wall_seconds": 3600, "ticks": 216000},
    })
    assert orch._bundle_env_overrides["https://github.com/org/bundle"]["scenario"] == "freeplay"

    merged = orch._merge_task_env(
        orch._bundle_env_overrides["https://github.com/org/bundle"],
        {"factorio_version": "2.0.0"},  # trigger override
    )
    assert merged["factorio_version"] == "2.0.0"   # trigger wins
    assert merged["scenario"] == "freeplay"         # bundle default
    assert merged["map_seed"] == "999"              # bundle default (stringified)
    assert merged["budget"]["wall_seconds"] == 3600  # bundle default


def test_bundle_env_save_ref_conversion():
    """bundle.yaml save section is converted to save_ref blob_ref shape."""
    orch = _make_orchestrator()
    bundle_env = {
        "save": {
            "uri": "s3://yoitsu/saves/v3.zip",
            "digest": "sha256:cd34",
            "size": 8421376,
        },
    }
    merged = orch._merge_task_env(bundle_env, None)
    assert merged["save_ref"]["uri"] == "s3://yoitsu/saves/v3.zip"
    assert merged["save_ref"]["digest"] == "sha256:cd34"
    assert merged["save_ref"]["size"] == 8421376


# ---------------------------------------------------------------------------
# Issue #2: map_seed type normalization (both bundle and trigger → str)
# ---------------------------------------------------------------------------

def test_map_seed_normalized_to_str_from_trigger():
    """Trigger-supplied map_seed (int) is stringified, same as bundle side."""
    orch = _make_orchestrator()
    merged = orch._merge_task_env(None, {"map_seed": 99999})
    assert merged["map_seed"] == "99999"


def test_map_seed_normalized_to_str_from_both():
    """Both bundle (int) and trigger (int) produce str — comparable."""
    orch = _make_orchestrator()
    merged = orch._merge_task_env(
        {"map_seed": 111},
        {"map_seed": 222},  # trigger overrides
    )
    assert merged["map_seed"] == "222"
    assert isinstance(merged["map_seed"], str)


# ---------------------------------------------------------------------------
# Issue #3: _bundle_env_overrides participates in checkpoint roundtrip
# ---------------------------------------------------------------------------

def test_bundle_env_overrides_serialized():
    """serialize_state includes bundle_env_overrides; deserialize restores it."""
    orch = _make_orchestrator()
    orch.register_bundle_env("https://github.com/org/bundle", {
        "factorio_version": "1.1.110",
    })

    data = orch.serialize_state()
    assert "bundle_env_overrides" in data
    assert data["bundle_env_overrides"]["https://github.com/org/bundle"]["factorio_version"] == "1.1.110"

    orch2 = _make_orchestrator()
    orch2.deserialize_state(data)
    assert orch2._bundle_env_overrides["https://github.com/org/bundle"]["factorio_version"] == "1.1.110"
