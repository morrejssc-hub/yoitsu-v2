"""Tests for capability module - new contract.

These tests verify the new CapabilityContext/CapabilityResult contract
without requiring a Trenni fake server.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from yoitsu_contracts.capability import (
    CapabilityContext,
    CapabilityError,
    CapabilityResult,
    EventSpec,
    run_capability_finalize,
    run_capability_setup,
)


def test_event_spec_dataclass() -> None:
    """EventSpec should have type and data fields."""
    event = EventSpec(type="capability.test.event", data={"job_id": "test-123"})
    assert event.type == "capability.test.event"
    assert event.data == {"job_id": "test-123"}


def test_event_spec_default_data() -> None:
    """EventSpec should have default empty data dict."""
    event = EventSpec(type="capability.test.event")
    assert event.data == {}


def test_capability_context_dataclass() -> None:
    """CapabilityContext should have all required fields."""
    ctx = CapabilityContext(
        job_id="job-123",
        task_id="task-456",
        goal="test goal",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
        bundle_sha="abc123",
        task_env_ref={"factorio_version": "1.1.110"},
    )
    assert ctx.job_id == "job-123"
    assert ctx.task_id == "task-456"
    assert ctx.goal == "test goal"
    assert ctx.trenni_url == "http://trenni.test"
    assert ctx.pod_token == "token-abc"
    assert ctx.bundle_path == Path("/bundle")
    assert ctx.workspace_path == Path("/target")
    assert ctx.role == "worker"
    assert ctx.bundle_sha == "abc123"
    assert ctx.task_env_ref == {"factorio_version": "1.1.110"}
    assert ctx.agent_result is None


def test_capability_context_defaults() -> None:
    """CapabilityContext should have default values for optional fields."""
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )
    assert ctx.task_id == ""
    assert ctx.goal == ""
    assert ctx.bundle_sha == ""
    assert ctx.task_env_ref is None
    assert ctx.agent_result is None


def test_capability_result_success() -> None:
    """CapabilityResult ok=True should indicate success."""
    result = CapabilityResult(
        ok=True,
        events=[EventSpec(type="test.event", data={"foo": "bar"})],
    )
    assert result.ok is True
    assert len(result.events) == 1
    assert result.error is None


def test_capability_result_failure() -> None:
    """CapabilityResult ok=False should indicate failure with error."""
    result = CapabilityResult(
        ok=False,
        events=[EventSpec(type="test.event", data={"foo": "bar"})],
        error="Something went wrong",
    )
    assert result.ok is False
    assert result.error == "Something went wrong"


def test_capability_result_defaults() -> None:
    """CapabilityResult should have default empty events."""
    result = CapabilityResult(ok=True)
    assert result.events == []


def test_capability_error() -> None:
    """CapabilityError should contain capability name, error, and events."""
    events = [EventSpec(type="coordinator.capability.failed", data={"job_id": "test"})]
    exc = CapabilityError("test_cap", "Something failed", events)
    assert exc.capability_name == "test_cap"
    assert exc.error == "Something failed"
    assert exc.events == events
    assert str(exc) == "Capability 'test_cap' failed: Something failed"


def test_run_capability_setup_collects_events() -> None:
    """run_capability_setup should collect events from successful capabilities."""
    # Create a mock capability module
    cap_module = ModuleType("_cap_test_cap")
    cap_module.__name__ = "_cap_test_cap"

    def setup(ctx: CapabilityContext) -> CapabilityResult:
        return CapabilityResult(
            ok=True,
            events=[
                EventSpec(
                    type="coordinator.capability.completed",
                    data={
                        "job_id": ctx.job_id,
                        "name": "test_cap",
                        "phase": "setup",
                        "details": {"step": "started"},
                    },
                ),
                EventSpec(
                    type="coordinator.capability.completed",
                    data={
                        "job_id": ctx.job_id,
                        "name": "test_cap",
                        "phase": "setup",
                        "details": {"step": "ready", "port": 8080},
                    },
                ),
            ],
        )

    def finalize(ctx: CapabilityContext) -> CapabilityResult:
        return CapabilityResult(ok=True)

    cap_module.setup = setup
    cap_module.finalize = finalize

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )

    events = run_capability_setup([cap_module], ctx)

    assert len(events) == 2
    assert events[0].type == "coordinator.capability.completed"
    assert events[0].data["name"] == "test_cap"
    assert events[0].data["details"]["step"] == "started"
    assert events[1].type == "coordinator.capability.completed"
    assert events[1].data["details"]["port"] == 8080


def test_run_capability_finalize_collects_events() -> None:
    """run_capability_finalize should collect events from successful capabilities."""
    # Create a mock capability module
    cap_module = ModuleType("_cap_test_cap")
    cap_module.__name__ = "_cap_test_cap"

    def setup(ctx: CapabilityContext) -> CapabilityResult:
        return CapabilityResult(ok=True)

    def finalize(ctx: CapabilityContext) -> CapabilityResult:
        return CapabilityResult(
            ok=True,
            events=[
                EventSpec(
                    type="coordinator.capability.completed",
                    data={
                        "job_id": ctx.job_id,
                        "name": "test_cap",
                        "phase": "finalize",
                        "details": {"step": "stopped"},
                    },
                ),
            ],
        )

    cap_module.setup = setup
    cap_module.finalize = finalize

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
        agent_result={"success": True},
    )

    events = run_capability_finalize([cap_module], ctx)

    assert len(events) == 1
    assert events[0].type == "coordinator.capability.completed"
    assert events[0].data["phase"] == "finalize"
    assert events[0].data["details"]["step"] == "stopped"


def test_run_capability_setup_raises_on_failure() -> None:
    """run_capability_setup should raise CapabilityError when capability fails."""
    cap_module = ModuleType("_cap_fail_cap")
    cap_module.__name__ = "_cap_fail_cap"

    def setup(ctx: CapabilityContext) -> CapabilityResult:
        return CapabilityResult(
            ok=False,
            events=[
                EventSpec(
                    type="coordinator.capability.failed",
                    data={
                        "job_id": ctx.job_id,
                        "name": "fail_cap",
                        "phase": "setup",
                        "details": {"step": "attempted"},
                    },
                ),
            ],
            error="Setup failed",
        )

    def finalize(ctx: CapabilityContext) -> CapabilityResult:
        return CapabilityResult(ok=True)

    cap_module.setup = setup
    cap_module.finalize = finalize

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )

    with pytest.raises(CapabilityError) as exc_info:
        run_capability_setup([cap_module], ctx)

    assert exc_info.value.capability_name == "fail_cap"
    assert exc_info.value.error == "Setup failed"
    # Should include the original events plus capability.failed
    assert len(exc_info.value.events) == 2
    assert exc_info.value.events[0].type == "coordinator.capability.failed"
    assert exc_info.value.events[0].data["details"]["step"] == "attempted"
    assert exc_info.value.events[1].type == "coordinator.capability.failed"
    assert exc_info.value.events[1].data["name"] == "fail_cap"
    assert exc_info.value.events[1].data["phase"] == "setup"


def test_run_capability_finalize_raises_on_failure() -> None:
    """run_capability_finalize should raise CapabilityError when capability fails."""
    cap_module = ModuleType("_cap_fail_cap")
    cap_module.__name__ = "_cap_fail_cap"

    def setup(ctx: CapabilityContext) -> CapabilityResult:
        return CapabilityResult(ok=True)

    def finalize(ctx: CapabilityContext) -> CapabilityResult:
        return CapabilityResult(
            ok=False,
            events=[
                EventSpec(
                    type="coordinator.capability.failed",
                    data={
                        "job_id": ctx.job_id,
                        "name": "fail_cap",
                        "phase": "finalize",
                        "details": {"step": "cleanup_started"},
                    },
                ),
            ],
            error="Cleanup failed",
        )

    cap_module.setup = setup
    cap_module.finalize = finalize

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )

    with pytest.raises(CapabilityError) as exc_info:
        run_capability_finalize([cap_module], ctx)

    assert exc_info.value.capability_name == "fail_cap"
    assert exc_info.value.error == "Cleanup failed"
    assert exc_info.value.events[1].type == "coordinator.capability.failed"
    assert exc_info.value.events[1].data["phase"] == "finalize"


def test_run_capability_setup_handles_legacy_capabilities() -> None:
    """run_capability_setup should handle legacy capabilities that return None."""
    cap_module = ModuleType("_cap_legacy")
    cap_module.__name__ = "_cap_legacy"

    def setup(ctx: CapabilityContext) -> None:
        # Legacy capability returns None
        pass

    def finalize(ctx: CapabilityContext) -> None:
        pass

    cap_module.setup = setup
    cap_module.finalize = finalize

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )

    # Should not raise, returns empty events list
    events = run_capability_setup([cap_module], ctx)
    assert events == []


def test_run_capability_setup_handles_legacy_exceptions() -> None:
    """run_capability_setup should handle legacy capabilities that raise."""
    cap_module = ModuleType("_cap_legacy_raise")
    cap_module.__name__ = "_cap_legacy_raise"

    def setup(ctx: CapabilityContext) -> None:
        raise RuntimeError("Legacy error")

    def finalize(ctx: CapabilityContext) -> None:
        pass

    cap_module.setup = setup
    cap_module.finalize = finalize

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )

    with pytest.raises(CapabilityError) as exc_info:
        run_capability_setup([cap_module], ctx)

    assert exc_info.value.capability_name == "legacy_raise"
    assert exc_info.value.error == "Legacy error"
    assert exc_info.value.events[0].type == "coordinator.capability.failed"
    assert exc_info.value.events[0].data["phase"] == "setup"


def test_multiple_capabilities_all_success() -> None:
    """Multiple successful capabilities should aggregate events."""
    cap1 = ModuleType("_cap_one")
    cap1.__name__ = "_cap_one"
    cap1.setup = lambda ctx: CapabilityResult(
        ok=True,
        events=[EventSpec("coordinator.capability.completed", {"name": "one", "phase": "setup", "details": {"a": 1}})],
    )
    cap1.finalize = lambda ctx: CapabilityResult(
        ok=True,
        events=[EventSpec("coordinator.capability.completed", {"name": "one", "phase": "finalize"})],
    )

    cap2 = ModuleType("_cap_two")
    cap2.__name__ = "_cap_two"
    cap2.setup = lambda ctx: CapabilityResult(
        ok=True,
        events=[EventSpec("coordinator.capability.completed", {"name": "two", "phase": "setup", "details": {"b": 2}})],
    )
    cap2.finalize = lambda ctx: CapabilityResult(
        ok=True,
        events=[EventSpec("coordinator.capability.completed", {"name": "two", "phase": "finalize"})],
    )

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )

    setup_events = run_capability_setup([cap1, cap2], ctx)
    assert len(setup_events) == 2
    assert setup_events[0].type == "coordinator.capability.completed"
    assert setup_events[0].data["name"] == "one"
    assert setup_events[1].data["name"] == "two"

    finalize_events = run_capability_finalize([cap1, cap2], ctx)
    assert len(finalize_events) == 2
    assert finalize_events[0].data["name"] == "one"
    assert finalize_events[1].data["name"] == "two"


def test_capability_failure_preserves_previous_events() -> None:
    """When second capability raises, previous capability events should be preserved.

    This verifies the fix: CapabilityError should include all_events, not just
    the error_event from the failing capability.
    """
    cap1 = ModuleType("_cap_first")
    cap1.__name__ = "_cap_first"
    cap1.setup = lambda ctx: CapabilityResult(
        ok=True,
        events=[
            EventSpec(
                "coordinator.capability.completed",
                {
                    "job_id": ctx.job_id,
                    "name": "first",
                    "phase": "setup",
                    "details": {"step": "started"},
                },
            )
        ],
    )
    cap1.finalize = lambda ctx: CapabilityResult(ok=True)

    cap2 = ModuleType("_cap_second")
    cap2.__name__ = "_cap_second"

    def cap2_setup(ctx: CapabilityContext) -> None:
        raise RuntimeError("Second capability failed")

    cap2.setup = cap2_setup
    cap2.finalize = lambda ctx: CapabilityResult(ok=True)

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )

    with pytest.raises(CapabilityError) as exc_info:
        run_capability_setup([cap1, cap2], ctx)

    # Should include cap1's event AND the capability.failed event
    assert len(exc_info.value.events) == 2
    assert exc_info.value.events[0].type == "coordinator.capability.completed"
    assert exc_info.value.events[0].data["name"] == "first"
    assert exc_info.value.events[1].type == "coordinator.capability.failed"
    assert exc_info.value.events[1].data["name"] == "second"
    assert exc_info.value.events[1].data["phase"] == "setup"


def test_run_capability_setup_rejects_non_canonical_event_types() -> None:
    """Bundles must not emit legacy or ad-hoc event types.

    Per event-taxonomy.md §3.5, capability sub-semantics belong in data.name /
    data.details, not in the event type. The framework enforces this so that
    Pasloe's capability domain routing works uniformly.
    """
    cap_module = ModuleType("_cap_legacy_types")
    cap_module.__name__ = "_cap_legacy_types"
    cap_module.setup = lambda ctx: CapabilityResult(
        ok=True,
        events=[EventSpec(type="capability.git.cloned", data={"job_id": ctx.job_id})],
    )
    cap_module.finalize = lambda ctx: CapabilityResult(ok=True)

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )

    with pytest.raises(CapabilityError) as exc_info:
        run_capability_setup([cap_module], ctx)

    assert exc_info.value.capability_name == "legacy_types"
    assert "non_canonical_event_type" in exc_info.value.events[-1].data["error"]
    assert exc_info.value.events[-1].type == "coordinator.capability.failed"


def test_run_capability_finalize_rejects_non_canonical_event_types() -> None:
    cap_module = ModuleType("_cap_legacy_types_fin")
    cap_module.__name__ = "_cap_legacy_types_fin"
    cap_module.setup = lambda ctx: CapabilityResult(ok=True)
    cap_module.finalize = lambda ctx: CapabilityResult(
        ok=True,
        events=[EventSpec(type="capability.git.pushed", data={})],
    )

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )

    with pytest.raises(CapabilityError) as exc_info:
        run_capability_finalize([cap_module], ctx)

    assert "non_canonical_event_type" in exc_info.value.events[-1].data["error"]
    assert exc_info.value.events[-1].data["phase"] == "finalize"


def test_capability_result_without_error_on_failure() -> None:
    """CapabilityResult ok=False without error should use 'Unknown error'."""
    cap_module = ModuleType("_cap_no_error")
    cap_module.__name__ = "_cap_no_error"
    cap_module.setup = lambda ctx: CapabilityResult(ok=False, events=[])
    cap_module.finalize = lambda ctx: CapabilityResult(ok=True)

    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni.test",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
    )

    with pytest.raises(CapabilityError) as exc_info:
        run_capability_setup([cap_module], ctx)

    assert exc_info.value.error == "Unknown error"
