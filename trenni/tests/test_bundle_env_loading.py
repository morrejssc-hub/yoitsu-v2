"""Tests for ControlPlane bundle environment loading.

Covers:
- _all_known_bundle_urls collects unique bundle URLs from tasks
- pending_bundle_envs signal from Orchestrator
- _load_single_bundle_env failure paths (bad URL, no bundle.yaml, no task_environment)
- Integration: pending set drained after tick
"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from trenni.control_plane import ControlPlane
from trenni.orchestrator import Orchestrator
from trenni.state import TaskState


def _make_fake_orchestrator() -> Orchestrator:
    """Real Orchestrator with a fake Supervisor (no pod runtime needed)."""
    class FakeSupervisor:
        def launch_job(self, job, on_exit=None, emit_event=None):
            return f"yoitsu-{job.job_id[:12]}"

    from trenni.settings import TrenniSettings
    settings = TrenniSettings(
        pasloe_url="http://localhost:8080",
        coordinator_image="test:latest",
        agent_image="test:latest",
    )
    return Orchestrator(settings, FakeSupervisor())


# ---------------------------------------------------------------------------
# Orchestrator pending_bundle_envs signal
# ---------------------------------------------------------------------------

def test_pending_bundle_envs_empty_initially():
    orch = _make_fake_orchestrator()
    assert orch.pending_bundle_envs() == set()


def test_handle_trigger_adds_to_pending_set():
    """Live trigger for an unknown bundle_url adds it to the pending set."""
    orch = _make_fake_orchestrator()
    event = {
        "type": "trigger.manual.received",
        "id": "evt-1",
        "ts": "2026-04-23T12:00:00Z",
        "data": {
            "task_id": "task-1",
            "goal": "test",
            "bundle_url": "https://github.com/org/factorio-bundle",
            "role": "worker",
        },
    }
    orch.process_events([event])
    orch.drain_emissions()

    pending = orch.pending_bundle_envs()
    assert "https://github.com/org/factorio-bundle" in pending


def test_handle_trigger_pending_set_includes_bundle_ref():
    orch = _make_fake_orchestrator()
    event = {
        "type": "trigger.manual.received",
        "id": "evt-ref",
        "ts": "2026-04-23T12:00:00Z",
        "data": {
            "task_id": "task-ref",
            "goal": "test",
            "bundle_url": "https://github.com/org/factorio-bundle",
            "bundle_ref": "abc123",
            "role": "worker",
        },
    }

    orch.process_events([event])
    orch.drain_emissions()

    assert orch._bundle_env_key("https://github.com/org/factorio-bundle", "abc123") in orch.pending_bundle_envs()


def test_pending_set_not_populated_during_replay():
    """Replay does not add to pending_bundle_envs (suppress_emit gate)."""
    orch = _make_fake_orchestrator()
    event = {
        "type": "trigger.manual.received",
        "id": "evt-2",
        "ts": "2026-04-23T12:00:00Z",
        "data": {
            "task_id": "task-2",
            "goal": "replay test",
            "bundle_url": "https://github.com/org/factorio-bundle",
            "role": "worker",
        },
    }
    orch.replay([event])

    # Replay suppresses emissions; pending set should be empty
    assert orch.pending_bundle_envs() == set()


def test_mark_bundle_env_loaded_removes_from_pending():
    orch = _make_fake_orchestrator()
    orch._pending_bundle_envs.add("https://github.com/org/bundle")
    orch.mark_bundle_env_loaded("https://github.com/org/bundle")
    assert "https://github.com/org/bundle" not in orch.pending_bundle_envs()


def test_pending_bundle_envs_returns_copy():
    """Modifying the returned set doesn't affect the internal state."""
    orch = _make_fake_orchestrator()
    orch._pending_bundle_envs.add("https://github.com/org/bundle")
    copy = orch.pending_bundle_envs()
    copy.clear()
    assert "https://github.com/org/bundle" in orch.pending_bundle_envs()


# ---------------------------------------------------------------------------
# _load_single_bundle_env failure paths (git clone error handling)
# ---------------------------------------------------------------------------

class _FakeControlPlaneDeps:
    """Minimal ControlPlane for testing _load_single_bundle_env."""
    pass


def _make_cp_for_env_test() -> ControlPlane:
    from trenni.settings import TrenniSettings
    settings = TrenniSettings(
        pasloe_url="http://localhost:8080",
        coordinator_image="test:latest",
        agent_image="test:latest",
    )
    orch = _make_fake_orchestrator()
    return ControlPlane(settings, orch)


def test_load_bundle_env_invalid_url_does_not_raise():
    """An invalid git URL should not raise; it logs and returns."""
    cp = _make_cp_for_env_test()
    # Should not raise
    cp._load_single_bundle_env("https://github.com/this-repo-does-not-exist-xyz-123")


def test_load_bundle_env_timeout_does_not_raise():
    """A slow/unreachable git remote should not raise (timeout)."""
    cp = _make_cp_for_env_test()
    with patch("subprocess.run") as mock_run:
        mock_run.side_effect = subprocess.TimeoutExpired(cmd="git clone", timeout=5)
        cp._load_single_bundle_env("https://github.com/some/bundle")
        # Should not raise


def test_load_bundle_env_git_failure_does_not_raise():
    """git clone returning non-zero should not raise."""
    cp = _make_cp_for_env_test()
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = SimpleNamespace(
            returncode=128,
            stderr="fatal: repository not found\n",
        )
        cp._load_single_bundle_env("https://github.com/some/bundle")
        # Should not raise


def test_load_bundle_env_no_bundle_yaml_does_not_raise():
    """A git repo without bundle.yaml should not raise."""
    cp = _make_cp_for_env_test()
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = SimpleNamespace(returncode=0, stderr="")

        # Create a temp dir without bundle.yaml
        import tempfile, os
        real_mkdtemp = tempfile.mkdtemp
        with patch("tempfile.mkdtemp") as mock_mkdtemp:
            tmpdir = real_mkdtemp(prefix="yoitsu-test-no-bundle-")
            # Don't create bundle.yaml
            mock_mkdtemp.return_value = tmpdir
            cp._load_single_bundle_env("https://github.com/some/bundle")
            # Cleanup
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)
        # Should not raise; no task_environment registered
        assert "https://github.com/some/bundle" not in cp._tm._bundle_env_overrides


def test_load_bundle_env_no_task_environment_section():
    """A bundle.yaml without task_environment section should not register anything."""
    cp = _make_cp_for_env_test()
    import tempfile, os, yaml, shutil

    tmpdir = tempfile.mkdtemp(prefix="yoitsu-test-no-env-")
    try:
        with open(os.path.join(tmpdir, "bundle.yaml"), "w") as f:
            yaml.safe_dump({"name": "test-bundle", "default_role": "worker"}, f)

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = SimpleNamespace(returncode=0, stderr="")
            with patch("tempfile.mkdtemp", return_value=tmpdir):
                cp._load_single_bundle_env("https://github.com/some/bundle")

        assert "https://github.com/some/bundle" not in cp._tm._bundle_env_overrides
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_preload_trigger_bundle_envs_loads_new_urls():
    """_preload_trigger_bundle_envs scans trigger events and pre-loads new bundles."""
    cp = _make_cp_for_env_test()
    calls: list[str] = []

    def fake_load(url: str, *, bundle_ref: str = "") -> None:
        calls.append(url)
        cp._tm.register_bundle_env(url, {"factorio_version": "1.1.110"}, bundle_ref=bundle_ref)

    cp._load_single_bundle_env = fake_load  # type: ignore[method-assign]

    events = [
        {"type": "trigger.manual.received", "data": {"bundle_url": "https://x/a"}},
        {"type": "trigger.manual.received", "data": {"bundle_url": "https://x/a"}},  # dup
        {"type": "trigger.manual.received", "data": {"bundle_url": "https://x/b"}},
        {"type": "orchestrator.task.created", "data": {"bundle": "https://x/c"}},  # ignored
    ]
    cp._preload_trigger_bundle_envs(events)

    assert calls == ["https://x/a", "https://x/b"]


def test_preload_trigger_bundle_envs_skips_already_loaded():
    """Bundles already in _bundle_env_overrides are not re-cloned."""
    cp = _make_cp_for_env_test()
    cp._tm.register_bundle_env("https://x/known", {"factorio_version": "1.0"})
    calls: list[str] = []
    cp._load_single_bundle_env = lambda url, bundle_ref="": calls.append(url)  # type: ignore[method-assign]

    events = [
        {"type": "trigger.manual.received", "data": {"bundle_url": "https://x/known"}},
    ]
    cp._preload_trigger_bundle_envs(events)
    assert calls == []


def test_load_bundle_env_success_registers_env():
    """A bundle.yaml with task_environment should be registered."""
    cp = _make_cp_for_env_test()
    import tempfile, os, yaml, shutil

    tmpdir = tempfile.mkdtemp(prefix="yoitsu-test-env-")
    try:
        bundle_data = {
            "name": "test-bundle",
            "task_environment": {
                "factorio_version": "1.1.110",
                "scenario": "freeplay",
            },
        }
        with open(os.path.join(tmpdir, "bundle.yaml"), "w") as f:
            yaml.safe_dump(bundle_data, f)

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = SimpleNamespace(returncode=0, stderr="")
            with patch("tempfile.mkdtemp", return_value=tmpdir):
                cp._load_single_bundle_env("https://github.com/some/bundle")

        env = cp._tm._bundle_env_overrides.get("https://github.com/some/bundle")
        assert env is not None
        assert env["factorio_version"] == "1.1.110"
        assert env["scenario"] == "freeplay"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
