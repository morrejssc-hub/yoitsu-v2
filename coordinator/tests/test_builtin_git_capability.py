"""Tests for built-in git capability."""
from __future__ import annotations

from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest

from coordinator.builtin_capabilities import get_builtin_capability
from coordinator.builtin_capabilities.git import GitCapabilityConfig, setup, finalize
from coordinator.capability import CapabilityContext, CapabilityResult, EventSpec


def test_git_capability_is_builtin() -> None:
    """git should be registered as a built-in capability."""
    module = get_builtin_capability("git")
    assert module is not None
    assert hasattr(module, "setup")
    assert hasattr(module, "finalize")


def test_builtin_capability_none_for_unknown() -> None:
    """get_builtin_capability returns None for unknown names."""
    assert get_builtin_capability("unknown") is None


def test_git_capability_config_default_push_roles() -> None:
    """GitCapabilityConfig should have worker and architect as push roles."""
    config = GitCapabilityConfig()
    assert "worker" in config.push_roles
    assert "architect" in config.push_roles
    assert "reviewer" not in config.push_roles


def test_git_setup_returns_error_without_target_path() -> None:
    """setup should return error if target_path not provided."""
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        target_path=None,  # Missing
        role="worker",
        target_repo="git@example.com/target.git",
    )

    result = setup(ctx)

    assert result.ok is False
    assert "target_path" in result.error


def test_git_setup_returns_error_without_target_repo() -> None:
    """setup should return error if target_repo not available."""
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        target_path=Path("/target"),
        role="worker",
        target_repo="",  # Empty
    )

    with patch.dict("os.environ", {"TARGET_REPO": ""}, clear=True):
        result = setup(ctx)

    assert result.ok is False
    assert "TARGET_REPO" in result.error


def test_git_setup_clones_target_repo() -> None:
    """setup should clone target repo and emit capability.git.cloned."""
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        target_path=Path("/target"),
        role="worker",
        target_repo="git@example.com/target.git",
    )

    with patch("coordinator.builtin_capabilities.git.git_clone") as mock_clone:
        with patch("coordinator.builtin_capabilities.git.read_head_sha", return_value="abc123def456789"):
            result = setup(ctx)

    mock_clone.assert_called_once_with("git@example.com/target.git", "/target")
    assert result.ok is True
    assert len(result.events) == 1
    assert result.events[0].type == "capability.git.cloned"
    assert result.events[0].data["job_id"] == "job-123"
    assert result.events[0].data["target_sha"] == "abc123def456"  # Truncated to 12 chars


def test_git_finalize_pushes_for_worker_role() -> None:
    """finalize should push for worker role."""
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        target_path=Path("/target"),
        role="worker",
        target_repo="git@example.com/target.git",
    )

    with patch("coordinator.builtin_capabilities.git.git_push") as mock_push:
        with patch("coordinator.builtin_capabilities.git.read_head_sha", return_value="abc123def456"):
            result = finalize(ctx)

    mock_push.assert_called_once()
    assert result.ok is True
    assert len(result.events) == 1
    assert result.events[0].type == "capability.git.pushed"


def test_git_finalize_skips_push_for_reviewer_role() -> None:
    """finalize should skip push for reviewer role."""
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        target_path=Path("/target"),
        role="reviewer",  # Not in push_roles
        target_repo="git@example.com/target.git",
    )

    with patch("coordinator.builtin_capabilities.git.git_push") as mock_push:
        result = finalize(ctx)

    mock_push.assert_not_called()
    assert result.ok is True
    assert len(result.events) == 1
    assert result.events[0].type == "capability.git.push_skipped"
    assert result.events[0].data["role"] == "reviewer"


def test_git_finalize_no_target_path() -> None:
    """finalize should succeed silently if no target_path."""
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        target_path=None,
        role="worker",
    )

    result = finalize(ctx)

    assert result.ok is True
    assert result.events == []


def test_git_finalize_handles_push_failure_gracefully() -> None:
    """finalize should handle push failure gracefully (soft failure)."""
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        target_path=Path("/target"),
        role="worker",
        target_repo="git@example.com/target.git",
    )

    with patch("coordinator.builtin_capabilities.git.git_push", side_effect=RuntimeError("Push failed")):
        result = finalize(ctx)

    # Should still return ok=True (soft failure)
    assert result.ok is True
    assert len(result.events) == 1
    assert result.events[0].type == "capability.git.push_failed"
    assert "Push failed" in result.events[0].data["error"]


def test_git_setup_handles_clone_failure() -> None:
    """setup should return error on clone failure."""
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        target_path=Path("/target"),
        role="worker",
        target_repo="git@example.com/target.git",
    )

    with patch("coordinator.builtin_capabilities.git.git_clone", side_effect=RuntimeError("Clone failed")):
        result = setup(ctx)

    assert result.ok is False
    assert "Clone failed" in result.error


def test_load_capabilities_uses_builtin_git() -> None:
    """load_capabilities should load built-in git capability."""
    from coordinator.capability import load_capabilities

    # Create a fake bundle path with capabilities directory
    bundle_path = Path("/fake/bundle")

    with patch("pathlib.Path.is_dir", return_value=True):
        modules = load_capabilities(bundle_path, ["git"])

    assert len(modules) == 1
    assert modules[0].__name__ == "coordinator.builtin_capabilities.git"


def test_load_capabilities_mixed_builtin_and_bundle() -> None:
    """load_capabilities can load both builtin (git) and bundle capabilities.

    This test verifies the integration works end-to-end without complex mocking.
    """
    from coordinator.capability import load_capabilities

    # Mock bundle capability for a non-builtin name
    bundle_cap = ModuleType("_cap_custom")
    bundle_cap.setup = lambda ctx: CapabilityResult(ok=True)
    bundle_cap.finalize = lambda ctx: CapabilityResult(ok=True)

    bundle_path = Path("/fake/bundle")

    # Just test that git (builtin) loads correctly alongside a mocked custom
    with patch("pathlib.Path.is_dir", return_value=True):
        with patch("pathlib.Path.exists", return_value=True):
            with patch("coordinator.capability._load_module", return_value=bundle_cap):
                # git is builtin, custom needs _load_module
                modules = load_capabilities(bundle_path, ["git", "custom"])

    assert len(modules) == 2
    # First is builtin git (verify it has git functions)
    assert hasattr(modules[0], "setup")
    assert hasattr(modules[0], "finalize")
    # Second is bundle custom
    assert modules[1] == bundle_cap