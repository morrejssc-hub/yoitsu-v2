"""Supervisor environment-variable and token tests.

Uses FakeRuntime instead of monkeypatching the old _run() helper,
which no longer exists in the refactored Supervisor.
"""

import json

from trenni.supervisor import Supervisor
from trenni.state import JobState
from fake_runtime import FakeRuntime


def _make_runtime() -> FakeRuntime:
    return FakeRuntime()


def _make_manager(runtime: FakeRuntime | None = None) -> Supervisor:
    return Supervisor(
        pasloe_url="http://pasloe:8080",
        trenni_url="http://trenni:9090",
        runtime=runtime or _make_runtime(),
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


def test_coordinator_env_includes_bundle_ref_and_task_env_ref() -> None:
    manager = _make_manager()
    job = _make_job()
    job.bundle_ref = "abc123"
    job.task_env_ref = {"save_ref": {"uri": "s3://yoitsu/save.zip", "digest": "sha256:x", "size": 1}}

    env = manager._coordinator_env(job)

    assert env["BUNDLE_REF"] == "abc123"
    assert json.loads(env["TASK_ENV_REF"]) == job.task_env_ref


def test_coordinator_env_passes_s3_settings(monkeypatch) -> None:
    monkeypatch.setenv("S3_ENDPOINT", "https://s3.test")
    monkeypatch.setenv("S3_ACCESS_KEY", "access")
    monkeypatch.setenv("S3_SECRET_KEY", "secret")
    monkeypatch.setenv("S3_BUCKET", "yoitsu")
    monkeypatch.setenv("S3_REGION", "us-west-2")
    manager = _make_manager()
    job = _make_job()

    env = manager._coordinator_env(job)

    assert env["S3_ENDPOINT"] == "https://s3.test"
    assert env["S3_ACCESS_KEY"] == "access"
    assert env["S3_SECRET_KEY"] == "secret"
    assert env["S3_BUCKET"] == "yoitsu"
    assert env["S3_REGION"] == "us-west-2"


def test_coordinator_env_includes_pod_token_after_create_pod() -> None:
    """_create_pod must issue a token that _coordinator_env can pick up."""
    rt = _make_runtime()
    manager = _make_manager(rt)
    job = _make_job()

    token = manager._create_pod("pod-xyz")
    assert token and len(token) >= 32

    env = manager._coordinator_env(job, pod_id="pod-xyz")
    assert env["POD_TOKEN"] == token
    assert env["POD_ID"] == "pod-xyz"

    # Verify the runtime saw the create_pod call
    assert "pod-xyz" in rt.pods


def test_resolve_pod_by_token_round_trip() -> None:
    manager = _make_manager()

    token = manager._create_pod("pod-abc")
    assert manager.resolve_pod_by_token(token) == "pod-abc"
    assert manager.resolve_pod_by_token("not-a-real-token") is None


def test_destroy_job_revokes_token() -> None:
    rt = _make_runtime()
    manager = _make_manager(rt)

    token = manager._create_pod("pod-zap")
    assert manager.resolve_pod_by_token(token) == "pod-zap"

    manager.destroy_job("pod-zap")
    assert manager.resolve_pod_by_token(token) is None

    # Verify the runtime saw stop_pod + remove_pod
    assert len(rt.method_calls("stop_pod")) == 1
    assert len(rt.method_calls("remove_pod")) == 1


def test_coordinator_env_includes_pod_trenni_url() -> None:
    """_coordinator_env must inject POD_TRENNI_URL for coordinator fail-fast."""
    manager = _make_manager()
    job = _make_job()

    manager._create_pod("pod-test")
    env = manager._coordinator_env(job, pod_id="pod-test")

    assert env.get("POD_TRENNI_URL") == "http://trenni:9090"


def test_coordinator_env_includes_pasloe_source_keys() -> None:
    manager = _make_manager()
    manager.configure_pasloe_push_keys({
        "coordinator": "psk_coord",
        "runner": "psk_runner",
    })

    env = manager._coordinator_env(_make_job())

    assert env["PASLOE_PUSH_KEY_COORDINATOR"] == "psk_coord"
    assert env["PASLOE_PUSH_KEY_RUNNER"] == "psk_runner"


def test_coordinator_env_collapses_shared_pasloe_push_key() -> None:
    manager = _make_manager()
    manager.configure_pasloe_push_keys({
        "coordinator": "psk_internal",
        "runner": "psk_internal",
    })

    env = manager._coordinator_env(_make_job())

    assert env["PASLOE_PUSH_KEY"] == "psk_internal"
    assert env["PASLOE_SOURCE_ID"] == "yoitsu-internal"
    assert "PASLOE_PUSH_KEY_COORDINATOR" not in env
    assert "PASLOE_PUSH_KEY_RUNNER" not in env


def test_coordinator_env_includes_pod_volume_env_vars() -> None:
    """_coordinator_env must inject POD_BUNDLE_VOL, POD_TARGET_VOL, POD_COMMS_VOL."""
    manager = _make_manager()
    job = _make_job()

    manager._create_pod("pod-vols")
    env = manager._coordinator_env(job, pod_id="pod-vols")

    assert env.get("POD_BUNDLE_VOL") == "pod-vols-bundle-vol"
    assert env.get("POD_TARGET_VOL") == "pod-vols-target-vol"
    assert env.get("POD_COMMS_VOL") == "pod-vols-comms-vol"


def test_coordinator_env_all_pod_vars_present() -> None:
    """All 6 POD_* env vars required by coordinator must be injected."""
    manager = _make_manager()
    job = _make_job()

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


def test_start_container_in_pod_delegates_to_runtime() -> None:
    """start_container_in_pod should call runtime.run_container."""
    rt = _make_runtime()
    manager = _make_manager(rt)

    manager._create_pod("pod-sc")
    cid = manager.start_container_in_pod(
        "pod-sc",
        name="agent",
        image="runner:dev",
        env={"JOB_ID": "j1"},
        volumes=["vol:/mount:rw"],
        command=["--bundle", "/b"],
    )

    assert cid == "pod-sc-agent"
    assert "pod-sc-agent" in rt.containers
    rec = rt.containers["pod-sc-agent"]
    assert rec.image == "runner:dev"
    assert rec.env["JOB_ID"] == "j1"
    assert rec.command == ["--bundle", "/b"]


def test_get_container_status_delegates_to_runtime() -> None:
    """get_container_status should return runtime inspect results."""
    rt = _make_runtime()
    manager = _make_manager(rt)

    manager._create_pod("pod-st")
    manager.start_container_in_pod(
        "pod-st", name="agent", image="img", env={}, volumes=[]
    )

    status = manager.get_container_status("pod-st", "pod-st-agent")
    assert status["state"] == "running"

    rt.set_container_exited("pod-st-agent", exit_code=42)
    status = manager.get_container_status("pod-st", "pod-st-agent")
    assert status["state"] == "exited"
    assert status["exit_code"] == 42


def test_stop_container_delegates_to_runtime() -> None:
    """stop_container should stop + remove via runtime."""
    rt = _make_runtime()
    manager = _make_manager(rt)

    manager._create_pod("pod-rm")
    manager.start_container_in_pod(
        "pod-rm", name="sidecar", image="img", env={}, volumes=[]
    )

    result = manager.stop_container("pod-rm", "pod-rm-sidecar")
    assert result is True
    assert "pod-rm-sidecar" not in rt.containers


def test_create_pod_creates_volumes() -> None:
    """_create_pod should create 4 named volumes."""
    rt = _make_runtime()
    manager = _make_manager(rt)

    manager._create_pod("pod-v")
    expected = {
        "pod-v-bundle-vol",
        "pod-v-target-vol",
        "pod-v-artifacts-vol",
        "pod-v-comms-vol",
    }
    assert expected.issubset(rt.volumes)
