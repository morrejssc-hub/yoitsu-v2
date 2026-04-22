"""Verify that PodmanCliRuntime and FakeRuntime satisfy the ContainerRuntime protocol."""

from __future__ import annotations


from trenni.runtime import ContainerRuntime, ContainerState
from trenni.runtime_podman_cli import PodmanCliRuntime
from fake_runtime import FakeRuntime


def test_podman_cli_runtime_is_container_runtime() -> None:
    """PodmanCliRuntime must structurally satisfy ContainerRuntime."""
    rt = PodmanCliRuntime(podman_socket="")
    assert isinstance(rt, ContainerRuntime)


def test_fake_runtime_is_container_runtime() -> None:
    """FakeRuntime must structurally satisfy ContainerRuntime."""
    rt = FakeRuntime()
    assert isinstance(rt, ContainerRuntime)


def test_container_state_fields() -> None:
    running = ContainerState(status="running")
    assert running.status == "running"
    assert running.exit_code is None

    exited = ContainerState(status="exited", exit_code=1)
    assert exited.status == "exited"
    assert exited.exit_code == 1


def test_container_state_is_frozen() -> None:
    state = ContainerState(status="running")
    try:
        state.status = "exited"  # type: ignore[misc]
        assert False, "ContainerState should be frozen"
    except AttributeError:
        pass


def test_fake_runtime_pod_lifecycle() -> None:
    rt = FakeRuntime()
    rt.create_pod("pod-1", network="host")
    assert "pod-1" in rt.pods

    rt.create_volume("pod-1-bundle-vol")
    assert "pod-1-bundle-vol" in rt.volumes

    rt.stop_pod("pod-1")
    rt.remove_pod("pod-1")
    assert "pod-1" not in rt.pods


def test_fake_runtime_container_lifecycle() -> None:
    rt = FakeRuntime()
    rt.create_pod("pod-1")

    name = rt.run_container(
        pod_id="pod-1",
        name="coordinator",
        image="coord:dev",
        env={"FOO": "bar"},
        volumes=["/vol:/mount:rw"],
    )
    assert name == "pod-1-coordinator"

    state = rt.inspect_container("pod-1-coordinator")
    assert state.status == "running"

    rt.set_container_exited("pod-1-coordinator", exit_code=0)
    state = rt.inspect_container("pod-1-coordinator")
    assert state.status == "exited"
    assert state.exit_code == 0

    assert rt.remove_container("pod-1-coordinator")
    assert not rt.remove_container("pod-1-coordinator")  # already gone


def test_fake_runtime_call_log() -> None:
    rt = FakeRuntime()
    rt.create_pod("p1")
    rt.create_volume("v1")

    assert len(rt.method_calls("create_pod")) == 1
    assert rt.method_calls("create_pod")[0]["pod_id"] == "p1"
    assert len(rt.method_calls("create_volume")) == 1
