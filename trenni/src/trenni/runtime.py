"""ContainerRuntime protocol — the backend abstraction for Pod/Container ops.

All Pod and Container lifecycle operations that Supervisor needs from the
underlying runtime are declared here as a typing.Protocol.  Supervisor depends
only on this interface; the concrete implementation (PodmanCliRuntime, or a
future alternative) is injected at construction time.

The protocol mirrors the six core operations from trenni-pod-runtime.md §5.1:
  create_pod, create_volume, run_container, inspect_container,
  stop_container, remove_container, stop_pod, remove_pod.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class ContainerState:
    """Snapshot of a container's current state.

    Attributes:
        status: One of ``"running"``, ``"exited"``, or ``"unknown"``.
        exit_code: Present only when *status* is ``"exited"``.
    """
    status: str
    exit_code: int | None = None


@runtime_checkable
class ContainerRuntime(Protocol):
    """Backend interface for Pod / Container lifecycle operations.

    Implementations must be thread-safe: ``inspect_container`` is called from
    the watcher thread while other methods run on the control-plane thread.
    """

    # -- Pod lifecycle -------------------------------------------------------

    def create_pod(self, pod_id: str, *, network: str | None = None) -> None:
        """Create a named pod.

        ``network=None`` uses the runtime's default (per-pod netns under podman),
        which keeps each pod isolated and avoids host-port contention.
        """
        ...

    def create_volume(self, name: str) -> None:
        """Create a named volume (idempotent — must not fail if exists)."""
        ...

    def stop_pod(self, pod_id: str, *, timeout: int = 10) -> None:
        """Stop all containers in the pod, waiting up to *timeout* seconds."""
        ...

    def remove_pod(self, pod_id: str, *, force: bool = True) -> None:
        """Remove a pod. Must not raise if the pod does not exist."""
        ...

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
        """Start a container inside *pod_id*. Returns the full container name."""
        ...

    def inspect_container(self, container_id: str) -> ContainerState:
        """Return the current state of a container."""
        ...

    def stop_container(self, container_id: str) -> None:
        """Stop a running container. Must not raise if already stopped."""
        ...

    def remove_container(
        self, container_id: str, *, force: bool = False
    ) -> bool:
        """Remove a container. Returns True if removal succeeded."""
        ...
