"""Tests for git capability contract behavior.

Uses fixtures/capabilities/git.py for testing. The actual git capability
used by bundles lives in bundle/capabilities/ and is versioned with bundle SHA.
"""
from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest

from yoitsu_contracts.capability import (
    CapabilityContext,
    CapabilityResult,
    EventSpec,
    load_capabilities,
    run_capability_setup,
    run_capability_finalize,
)


def _load_git_fixture() -> ModuleType:
    """Load the git capability fixture for testing."""
    import importlib.util
    fixture_path = Path(__file__).parent / "fixtures" / "capabilities" / "git.py"
    spec = importlib.util.spec_from_file_location("_cap_git_fixture", str(fixture_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load fixture from {fixture_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_git_fixture_has_setup_and_finalize() -> None:
    """Git fixture must expose setup() and finalize()."""
    git = _load_git_fixture()
    assert hasattr(git, "setup")
    assert hasattr(git, "finalize")


def test_git_setup_returns_error_without_workspace_path() -> None:
    """setup should return error if workspace_path not provided."""
    git = _load_git_fixture()
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=None,
        role="worker",
        workspace_repo="git@example.com/target.git",
    )

    result = git.setup(ctx)
    assert result.ok is False
    assert "workspace_path" in result.error


def test_git_setup_returns_error_without_workspace_repo() -> None:
    """setup should return error if workspace_repo not provided."""
    git = _load_git_fixture()
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
        workspace_repo="",  # Empty
    )

    result = git.setup(ctx)
    assert result.ok is False
    assert "workspace_repo" in result.error


def test_git_setup_emits_cloned_event() -> None:
    """setup should emit coordinator.capability.completed with name=git, phase=setup."""
    git = _load_git_fixture()
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
        workspace_repo="git@example.com/target.git",
    )

    result = git.setup(ctx)
    assert result.ok is True
    assert len(result.events) == 1
    evt = result.events[0]
    assert evt.type == "coordinator.capability.completed"
    assert evt.data["name"] == "git"
    assert evt.data["phase"] == "setup"
    assert evt.data["details"]["action"] == "cloned"


def test_git_finalize_pushes_for_worker_role() -> None:
    """finalize should push for worker role."""
    git = _load_git_fixture()
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
        workspace_repo="git@example.com/target.git",
    )

    result = git.finalize(ctx)
    assert result.ok is True
    assert len(result.events) == 1
    evt = result.events[0]
    assert evt.type == "coordinator.capability.completed"
    assert evt.data["name"] == "git"
    assert evt.data["phase"] == "finalize"
    assert evt.data["details"]["action"] == "pushed"


def test_git_finalize_pushes_for_architect_role() -> None:
    """finalize should push for architect role."""
    git = _load_git_fixture()
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="architect",
        workspace_repo="git@example.com/target.git",
    )

    result = git.finalize(ctx)
    assert result.ok is True
    evt = result.events[0]
    assert evt.type == "coordinator.capability.completed"
    assert evt.data["details"]["action"] == "pushed"


def test_git_finalize_skips_push_for_reviewer_role() -> None:
    """finalize should skip push for reviewer role."""
    git = _load_git_fixture()
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="reviewer",
        workspace_repo="git@example.com/target.git",
    )

    result = git.finalize(ctx)
    assert result.ok is True
    assert len(result.events) == 1
    evt = result.events[0]
    # push_skipped is expressed via details.skipped, not a separate event type
    assert evt.type == "coordinator.capability.completed"
    assert evt.data["name"] == "git"
    assert evt.data["phase"] == "finalize"
    assert evt.data["details"]["skipped"] is True
    assert "role" in evt.data["details"]["reason"]


def test_git_finalize_no_workspace_path() -> None:
    """finalize should succeed silently if no workspace_path."""
    git = _load_git_fixture()
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=None,
        role="worker",
    )

    result = git.finalize(ctx)
    assert result.ok is True
    assert result.events == []


def test_load_capabilities_from_bundle() -> None:
    """load_capabilities should load from bundle/capabilities/, not builtin."""
    # Create a fake bundle path with the fixture as the capability
    fixture_path = Path(__file__).parent / "fixtures" / "capabilities" / "git.py"
    bundle_path = Path(__file__).parent / "fixtures"

    modules = load_capabilities(bundle_path, ["git"])
    assert len(modules) == 1
    assert hasattr(modules[0], "setup")
    assert hasattr(modules[0], "finalize")


def test_run_capability_setup_with_git_fixture() -> None:
    """run_capability_setup should work with git fixture."""
    git = _load_git_fixture()
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
        workspace_repo="git@example.com/target.git",
    )

    events = run_capability_setup([git], ctx)
    assert len(events) == 1
    assert events[0].type == "coordinator.capability.completed"
    assert events[0].data["details"]["action"] == "cloned"


def test_run_capability_finalize_with_git_fixture() -> None:
    """run_capability_finalize should work with git fixture."""
    git = _load_git_fixture()
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
        workspace_repo="git@example.com/target.git",
    )

    events = run_capability_finalize([git], ctx)
    assert len(events) == 1
    assert events[0].type == "coordinator.capability.completed"
    assert events[0].data["details"]["action"] == "pushed"