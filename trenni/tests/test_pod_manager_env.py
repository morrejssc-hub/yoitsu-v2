from trenni.pod_manager import PodManager
from trenni.state import JobState


def _make_manager() -> PodManager:
    return PodManager(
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
        target_repo="git@example.com/target.git",
        goal="do work",
    )


def test_coordinator_env_uses_job_target_repo() -> None:
    manager = _make_manager()
    job = _make_job()
    env = manager._coordinator_env(job)

    assert env["BUNDLE_REPO"] == "git@example.com/bundle.git"
    assert env["TARGET_REPO"] == "git@example.com/target.git"


def test_coordinator_env_includes_pod_token_after_create_pod(monkeypatch) -> None:
    """create_pod must issue a token that _coordinator_env can pick up."""
    manager = _make_manager()
    job = _make_job()

    # Stub podman invocations so create_pod doesn't shell out.
    import trenni.pod_manager as pm
    monkeypatch.setattr(pm, "_run", lambda *a, **kw: None)

    token = manager.create_pod("pod-xyz")
    assert token and len(token) >= 32

    env = manager._coordinator_env(job, pod_id="pod-xyz")
    assert env["POD_TOKEN"] == token
    assert env["POD_ID"] == "pod-xyz"


def test_resolve_pod_by_token_round_trip(monkeypatch) -> None:
    manager = _make_manager()
    import trenni.pod_manager as pm
    monkeypatch.setattr(pm, "_run", lambda *a, **kw: None)

    token = manager.create_pod("pod-abc")
    assert manager.resolve_pod_by_token(token) == "pod-abc"
    assert manager.resolve_pod_by_token("not-a-real-token") is None


def test_destroy_pod_revokes_token(monkeypatch) -> None:
    manager = _make_manager()
    import trenni.pod_manager as pm
    monkeypatch.setattr(pm, "_run", lambda *a, **kw: None)

    token = manager.create_pod("pod-zap")
    assert manager.resolve_pod_by_token(token) == "pod-zap"

    manager.destroy_pod("pod-zap")
    assert manager.resolve_pod_by_token(token) is None
