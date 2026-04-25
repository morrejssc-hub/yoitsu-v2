"""Tests for git capability contract behavior.

Uses fixtures/capabilities/git.py for testing. The actual git capability
used by bundles lives in bundle/capabilities/ and is versioned with bundle SHA.
"""
from __future__ import annotations

from pathlib import Path
from types import ModuleType, SimpleNamespace

import pygit2
import pytest

from yoitsu_contracts.capability import (
    CapabilityContext,
    CapabilityResult,
    EventSpec,
    load_capabilities,
    run_capability_finalize,
    run_capability_setup,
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


def _load_real_bundle_git() -> ModuleType:
    """Load the Factorio bundle's real git capability for focused tests."""
    import importlib.util
    cap_path = Path(__file__).parents[2] / "factorio-bundle" / "capabilities" / "git.py"
    spec = importlib.util.spec_from_file_location("_factorio_bundle_git", str(cap_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load capability from {cap_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _init_repo(path: Path) -> pygit2.Repository:
    repo = pygit2.init_repository(str(path), initial_head="main")
    author = pygit2.Signature("Test User", "test@example.com")
    tree_id = repo.TreeBuilder().write()
    commit_id = repo.create_commit(
        "refs/heads/main",
        author,
        author,
        "initial commit",
        tree_id,
        [],
    )
    repo.set_head("refs/heads/main")
    repo.checkout_tree(repo.get(commit_id))
    return repo


def _pr_stub(**_: object) -> dict[str, str | int]:
    return {
        "url": "https://api.github.com/repos/acme/target/pulls/7",
        "number": 7,
        "html_url": "https://github.com/acme/target/pull/7",
        "node_id": "PR_kwDOAAABCD",
    }


def _auto_merge_stub(*_: object, **__: object) -> dict[str, object]:
    return {
        "pullRequest": {
            "id": "PR_kwDOAAABCD",
            "autoMergeRequest": {
                "enabledAt": "2026-04-20T00:00:00Z",
                "mergeMethod": "SQUASH",
            },
        }
    }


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
        role="implementer",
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
        role="implementer",
        workspace_repo="",  # Empty
    )

    result = git.setup(ctx)
    assert result.ok is False
    assert "workspace_repo" in result.error


def test_git_setup_emits_cloned_event(tmp_path: Path) -> None:
    """setup should emit coordinator.capability.completed with name=git, phase=setup."""
    git = _load_git_fixture()
    repo = _init_repo(tmp_path)
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=tmp_path,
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
    assert evt.data["details"]["branch"] == "job/job-123"
    assert repo.head.shorthand == "job/job-123"


def test_git_finalize_pushes_for_worker_role(monkeypatch: pytest.MonkeyPatch) -> None:
    """finalize should push for worker role and open a PR."""
    git = _load_git_fixture()
    monkeypatch.setattr(git, "create_pull_request", _pr_stub)
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
        workspace_repo="git@example.com/target.git",
        agent_result=SimpleNamespace(summary="Automated summary"),
    )

    result = git.finalize(ctx)
    assert result.ok is True
    assert len(result.events) == 2
    push_evt, pr_evt = result.events
    assert push_evt.type == "coordinator.capability.completed"
    assert push_evt.data["name"] == "git"
    assert push_evt.data["phase"] == "finalize"
    assert push_evt.data["details"]["action"] == "pushed"
    assert push_evt.data["details"]["branch"] == "job/job-123"
    assert pr_evt.type == "coordinator.capability.completed"
    assert pr_evt.data["name"] == "git.pr_opened"
    assert pr_evt.data["pr_url"] == "https://github.com/acme/target/pull/7"
    assert pr_evt.data["pr_number"] == 7


def test_git_finalize_pushes_for_architect_role(monkeypatch: pytest.MonkeyPatch) -> None:
    """finalize should push for architect role."""
    git = _load_git_fixture()
    monkeypatch.setattr(git, "create_pull_request", _pr_stub)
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
    assert evt.data["details"]["branch"] == "job/job-123"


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
    bundle_path = Path(__file__).parent / "fixtures"

    modules = load_capabilities(bundle_path, ["git"])
    assert len(modules) == 1
    assert hasattr(modules[0], "setup")
    assert hasattr(modules[0], "finalize")


def test_run_capability_setup_with_git_fixture(tmp_path: Path) -> None:
    """run_capability_setup should work with git fixture."""
    git = _load_git_fixture()
    _init_repo(tmp_path)
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=tmp_path,
        role="worker",
        workspace_repo="git@example.com/target.git",
    )

    events = run_capability_setup([git], ctx)
    assert len(events) == 1
    assert events[0].type == "coordinator.capability.completed"
    assert events[0].data["details"]["action"] == "cloned"
    assert events[0].data["details"]["branch"] == "job/job-123"


def test_run_capability_finalize_with_git_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    """run_capability_finalize should work with git fixture."""
    git = _load_git_fixture()
    monkeypatch.setattr(git, "create_pull_request", _pr_stub)
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
        workspace_repo="git@example.com/target.git",
        agent_result=SimpleNamespace(summary="Automated summary"),
    )

    events = run_capability_finalize([git], ctx)
    assert len(events) == 2
    assert events[0].type == "coordinator.capability.completed"
    assert events[0].data["details"]["action"] == "pushed"
    assert events[1].data["name"] == "git.pr_opened"


def test_git_checkout_work_branch_sets_head_for_unborn_repo(tmp_path: Path) -> None:
    """git_checkout_work_branch should retarget unborn repos to a job branch."""
    from coordinator.git_ops import git_checkout_work_branch

    repo = pygit2.init_repository(str(tmp_path), initial_head="main")

    branch_name = git_checkout_work_branch(tmp_path, "job-456")

    assert branch_name == "job/job-456"
    assert repo.head_is_unborn is True
    assert repo.lookup_reference("HEAD").target == "refs/heads/job/job-456"


def test_real_git_setup_clones_and_checks_out_job_branch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    git = _load_real_bundle_git()
    workspace = tmp_path / "workspace"

    def fake_clone(remote_url: str, dest: str) -> Path:
        assert remote_url == "git@github.com:acme/target.git"
        assert Path(dest) == workspace
        workspace.mkdir()
        _init_repo(workspace)
        return workspace

    monkeypatch.setattr(git, "git_clone", fake_clone)
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=workspace,
        role="implementer",
        workspace_repo="git@github.com:acme/target.git",
    )

    result = git.setup(ctx)

    assert result.ok is True
    assert len(result.events) == 1
    evt = result.events[0]
    assert evt.type == "coordinator.capability.completed"
    assert evt.data["name"] == "git.cloned"
    assert evt.data["branch"] == "job/job-123"
    assert evt.data["workspace_sha"]
    repo = pygit2.Repository(str(workspace))
    assert repo.head.shorthand == "job/job-123"


def test_real_git_finalize_pushes_branch_opens_pr_and_enables_auto_merge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    git = _load_real_bundle_git()
    calls: dict[str, object] = {}

    def fake_push(repo_path: Path, remote_url: str, *, branch: str) -> None:
        calls["push"] = {
            "repo_path": repo_path,
            "remote_url": remote_url,
            "branch": branch,
        }

    def fake_create_pull_request(**kwargs: object) -> dict[str, str | int]:
        calls["pr"] = kwargs
        return _pr_stub()

    def fake_enable_auto_merge(pr_node_id: str, *, merge_method: str) -> dict[str, object]:
        calls["auto_merge"] = {
            "pr_node_id": pr_node_id,
            "merge_method": merge_method,
        }
        return _auto_merge_stub()

    monkeypatch.setattr(git, "git_push", fake_push)
    monkeypatch.setattr(git, "read_head_sha", lambda _: "abcdef1234567890")
    monkeypatch.setattr(git, "create_pull_request", fake_create_pull_request)
    monkeypatch.setattr(git, "enable_pr_auto_merge", fake_enable_auto_merge)
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="implementer",
        workspace_repo="git@github.com:acme/target.git",
        agent_result=SimpleNamespace(summary="Automated summary"),
    )

    result = git.finalize(ctx)

    assert result.ok is True
    assert [event.data["name"] for event in result.events] == [
        "git.pushed",
        "git.pr_opened",
        "git.auto_merge_enabled",
    ]
    assert calls["push"] == {
        "repo_path": Path("/target"),
        "remote_url": "git@github.com:acme/target.git",
        "branch": "job/job-123",
    }
    assert calls["pr"] == {
        "remote_url": "git@github.com:acme/target.git",
        "head": "job/job-123",
        "base": "main",
        "title": "[job-123] Automated changes",
        "body": "Automated summary",
    }
    assert calls["auto_merge"] == {
        "pr_node_id": "PR_kwDOAAABCD",
        "merge_method": "SQUASH",
    }
    assert result.events[0].data["branch"] == "job/job-123"
    assert result.events[0].data["workspace_sha"] == "abcdef123456"
    assert result.events[1].data["pr_url"] == "https://github.com/acme/target/pull/7"
    assert result.events[1].data["pr_number"] == 7

    from coordinator.main import _extract_pr_url

    assert _extract_pr_url(result.events) == "https://github.com/acme/target/pull/7"


def test_real_git_finalize_skips_push_for_non_publish_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    git = _load_real_bundle_git()
    monkeypatch.setattr(git, "git_push", lambda *_, **__: pytest.fail("unexpected push"))
    monkeypatch.setattr(
        git,
        "create_pull_request",
        lambda *_, **__: pytest.fail("unexpected PR creation"),
    )
    monkeypatch.setattr(
        git,
        "enable_pr_auto_merge",
        lambda *_, **__: pytest.fail("unexpected auto-merge call"),
    )
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="reviewer",
        workspace_repo="git@github.com:acme/target.git",
    )

    result = git.finalize(ctx)

    assert result.ok is True
    assert len(result.events) == 1
    evt = result.events[0]
    assert evt.type == "coordinator.capability.completed"
    assert evt.data["name"] == "git.push_skipped"
    assert evt.data["role"] == "reviewer"


def test_real_git_finalize_skips_push_for_worker_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    git = _load_real_bundle_git()
    monkeypatch.setattr(git, "git_push", lambda *_, **__: pytest.fail("unexpected push"))
    monkeypatch.setattr(
        git,
        "create_pull_request",
        lambda *_, **__: pytest.fail("unexpected PR creation"),
    )
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="worker",
        workspace_repo="git@github.com:acme/target.git",
    )

    result = git.finalize(ctx)

    assert result.ok is True
    assert len(result.events) == 1
    assert result.events[0].data["name"] == "git.push_skipped"
    assert result.events[0].data["reason"] == "role_not_permitted_to_push"


def test_real_git_finalize_skips_push_when_workspace_is_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    git = _load_real_bundle_git()
    monkeypatch.setattr(git, "git_push", lambda *_, **__: pytest.fail("unexpected push"))
    monkeypatch.setattr(
        git,
        "create_pull_request",
        lambda *_, **__: pytest.fail("unexpected PR creation"),
    )
    monkeypatch.setattr(git, "read_head_sha", lambda _: "abcdef1234567890")
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="implementer",
        workspace_repo="git@github.com:acme/target.git",
        bundle_sha="abcdef1234567890",
    )

    result = git.finalize(ctx)

    assert result.ok is True
    assert len(result.events) == 1
    assert result.events[0].data["name"] == "git.push_skipped"
    assert result.events[0].data["reason"] == "no_workspace_changes"


def test_real_git_finalize_fails_when_auto_merge_api_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    git = _load_real_bundle_git()

    def fail_auto_merge(*_: object, **__: object) -> None:
        raise RuntimeError("auto-merge disabled")

    monkeypatch.setattr(git, "git_push", lambda *_, **__: None)
    monkeypatch.setattr(git, "read_head_sha", lambda _: "abcdef1234567890")
    monkeypatch.setattr(git, "create_pull_request", lambda **_: _pr_stub())
    monkeypatch.setattr(git, "enable_pr_auto_merge", fail_auto_merge)
    ctx = CapabilityContext(
        job_id="job-123",
        trenni_url="http://trenni:9090",
        pod_token="token-abc",
        bundle_path=Path("/bundle"),
        workspace_path=Path("/target"),
        role="implementer",
        workspace_repo="git@github.com:acme/target.git",
    )

    result = git.finalize(ctx)

    assert result.ok is False
    assert result.error == "auto-merge disabled"
    assert [event.data["name"] for event in result.events] == [
        "git.pushed",
        "git.pr_opened",
        "git.auto_merge_failed",
    ]
    assert result.events[1].data["pr_url"] == "https://github.com/acme/target/pull/7"
    assert result.events[2].type == "coordinator.capability.failed"
