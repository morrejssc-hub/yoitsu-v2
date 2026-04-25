"""In-memory fake ContainerRuntime for unit tests.

Records all calls so tests can assert on pod/container lifecycle operations
without shelling out to any real container engine.
"""

from __future__ import annotations

from dataclasses import dataclass

from trenni.runtime import ContainerState


@dataclass
class _ContainerRecord:
    pod_id: str
    name: str
    image: str
    env: dict[str, str]
    volumes: list[str]
    command: list[str] | None = None
    ports: list[str] | None = None
    state: str = "running"
    exit_code: int | None = None


class FakeRuntime:
    """ContainerRuntime that records operations in memory.

    Usage in tests::

        rt = FakeRuntime()
        supervisor = Supervisor(..., runtime=rt, ...)
        # exercise supervisor
        assert "yoitsu-abc-pod" in rt.pods
        assert rt.containers["yoitsu-abc-coordinator"].image == "coordinator:dev"
    """

    def __init__(self) -> None:
        self.pods: dict[str, str] = {}          # pod_id → network
        self.volumes: set[str] = set()
        self.containers: dict[str, _ContainerRecord] = {}  # full_name → record
        self.calls: list[tuple[str, dict]] = []  # (method, kwargs) log

    def _log(self, method: str, **kwargs: object) -> None:
        self.calls.append((method, kwargs))

    # -- Pod lifecycle -------------------------------------------------------

    def create_pod(self, pod_id: str, *, network: str | None = None) -> None:
        self._log("create_pod", pod_id=pod_id, network=network)
        self.pods[pod_id] = network or ""

    def create_volume(self, name: str) -> None:
        self._log("create_volume", name=name)
        self.volumes.add(name)

    def stop_pod(self, pod_id: str, *, timeout: int = 10) -> None:
        self._log("stop_pod", pod_id=pod_id, timeout=timeout)
        # Mark all containers in this pod as exited
        for rec in self.containers.values():
            if rec.pod_id == pod_id and rec.state == "running":
                rec.state = "exited"
                rec.exit_code = 0

    def remove_pod(self, pod_id: str, *, force: bool = True) -> None:
        self._log("remove_pod", pod_id=pod_id, force=force)
        self.pods.pop(pod_id, None)
        # Remove associated containers
        to_remove = [n for n, r in self.containers.items() if r.pod_id == pod_id]
        for n in to_remove:
            del self.containers[n]

    # -- Container lifecycle -------------------------------------------------

    def run_container(
        self,
        *,
        pod_id: str,
        name: str,
        image: str,
        env: dict[str, str],
        volumes: list[str],
        command: list[str] | None = None,
        ports: list[str] | None = None,
        detach: bool = True,
    ) -> str:
        full_name = f"{pod_id}-{name}"
        self._log(
            "run_container",
            pod_id=pod_id,
            name=name,
            image=image,
            env=env,
            volumes=volumes,
            command=command,
            ports=ports,
        )
        self.containers[full_name] = _ContainerRecord(
            pod_id=pod_id,
            name=name,
            image=image,
            env=dict(env),
            volumes=list(volumes),
            command=command,
            ports=ports,
        )
        return full_name

    def inspect_container(self, container_id: str) -> ContainerState:
        self._log("inspect_container", container_id=container_id)
        rec = self.containers.get(container_id)
        if rec is None:
            return ContainerState(status="unknown")
        return ContainerState(status=rec.state, exit_code=rec.exit_code)

    def stop_container(self, container_id: str) -> None:
        self._log("stop_container", container_id=container_id)
        rec = self.containers.get(container_id)
        if rec is not None:
            rec.state = "exited"
            rec.exit_code = 0

    def remove_container(
        self, container_id: str, *, force: bool = False
    ) -> bool:
        self._log("remove_container", container_id=container_id, force=force)
        if container_id in self.containers:
            del self.containers[container_id]
            return True
        return False

    # -- Test helpers --------------------------------------------------------

    def set_container_exited(
        self, container_id: str, exit_code: int = 0
    ) -> None:
        """Simulate container exit (useful for watcher tests)."""
        rec = self.containers.get(container_id)
        if rec is not None:
            rec.state = "exited"
            rec.exit_code = exit_code

    def method_calls(self, method: str) -> list[dict]:
        """Return all kwargs dicts for calls to the given method."""
        return [kw for m, kw in self.calls if m == method]
