from trenni.supervisor import Supervisor
from trenni.state import JobState

import pytest


def _make_manager() -> Supervisor:
    return Supervisor(
        pasloe_url="http://pasloe:8080",
        trenni_url="http://trenni:9090",
        coordinator_image="coordinator:dev",
        agent_image="runner:dev",
    )


def _make_job() -> JobState:
    return JobState(
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/target.git",
        goal="do work",
    )


def test_coordinator_env_uses_job_workspace_repo() -> None:
    manager = _make_manager()
    job = _make_job()
    env = manager._coordinator_env(job)

    assert env["BUNDLE_REPO"] == "git@example.com/bundle.git"
    assert env["WORKSPACE_REPO"] == "git@example.com/target.git"


def test_coordinator_env_includes_pod_token_after_create_pod(monkeypatch) -> None:
    """_create_pod must issue a token that _coordinator_env can pick up."""
    manager = _make_manager()
    job = _make_job()

    # Stub podman invocations so _create_pod doesn't shell out.
    import trenni.supervisor as jm
    monkeypatch.setattr(jm, "_run", lambda *a, **kw: None)

    token = manager._create_pod("pod-xyz")
    assert token and len(token) >= 32

    env = manager._coordinator_env(job, pod_id="pod-xyz")
    assert env["POD_TOKEN"] == token
    assert env["POD_ID"] == "pod-xyz"


def test_resolve_pod_by_token_round_trip(monkeypatch) -> None:
    manager = _make_manager()
    import trenni.supervisor as jm
    monkeypatch.setattr(jm, "_run", lambda *a, **kw: None)

    token = manager._create_pod("pod-abc")
    assert manager.resolve_pod_by_token(token) == "pod-abc"
    assert manager.resolve_pod_by_token("not-a-real-token") is None


def test_destroy_job_revokes_token(monkeypatch) -> None:
    manager = _make_manager()
    import trenni.supervisor as jm
    monkeypatch.setattr(jm, "_run", lambda *a, **kw: None)

    token = manager._create_pod("pod-zap")
    assert manager.resolve_pod_by_token(token) == "pod-zap"

    manager.destroy_job("pod-zap")
    assert manager.resolve_pod_by_token(token) is None


def test_coordinator_env_includes_pod_trenni_url(monkeypatch) -> None:
    """_coordinator_env must inject POD_TRENNI_URL for coordinator fail-fast."""
    manager = _make_manager()
    job = _make_job()
    import trenni.supervisor as jm
    monkeypatch.setattr(jm, "_run", lambda *a, **kw: None)

    manager._create_pod("pod-test")
    env = manager._coordinator_env(job, pod_id="pod-test")

    assert env.get("POD_TRENNI_URL") == "http://trenni:9090"


def test_coordinator_env_includes_pod_volume_env_vars(monkeypatch) -> None:
    """_coordinator_env must inject POD_BUNDLE_VOL, POD_TARGET_VOL, POD_COMMS_VOL."""
    manager = _make_manager()
    job = _make_job()
    import trenni.supervisor as jm
    monkeypatch.setattr(jm, "_run", lambda *a, **kw: None)

    manager._create_pod("pod-vols")
    env = manager._coordinator_env(job, pod_id="pod-vols")

    assert env.get("POD_BUNDLE_VOL") == "pod-vols-bundle-vol"
    assert env.get("POD_TARGET_VOL") == "pod-vols-target-vol"
    assert env.get("POD_COMMS_VOL") == "pod-vols-comms-vol"


def test_coordinator_env_all_pod_vars_present(monkeypatch) -> None:
    """All 6 POD_* env vars required by coordinator must be injected."""
    manager = _make_manager()
    job = _make_job()
    import trenni.supervisor as jm
    monkeypatch.setattr(jm, "_run", lambda *a, **kw: None)

    manager._create_pod("pod-all")
    env = manager._coordinator_env(job, pod_id="pod-all")

    # All 6 required POD_* vars
    required_pod_vars = [
        "POD_ID",
        "POD_TOKEN",
        "POD_TRENNI_URL",
        "POD_BUNDLE_VOL",
        "POD_TARGET_VOL",
        "POD_COMMS_VOL",
    ]
    for var in required_pod_vars:
        assert var in env, f"Missing {var}"
        assert env[var], f"Empty value for {var}"
