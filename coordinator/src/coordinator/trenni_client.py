"""HTTP client for Trenni's container primitives API."""

from __future__ import annotations

import os
import time
from typing import TypedDict

import httpx
from loguru import logger


class ContainerStatus(TypedDict):
    state: str
    exit_code: int | None


class PodStatus(TypedDict):
    pod_id: str
    state: str


class HealthStatus(TypedDict):
    status: str


class TrenniContainerClient:
    """Calls Trenni's container API endpoints.

    The pod is identified by a bearer token (`POD_TOKEN`) injected into
    the Coordinator's environment by Trenni at pod creation time. The
    server reverse-resolves token → pod_id, so pod_id never appears in
    request URLs or request bodies.
    """

    def __init__(
        self,
        base_url: str,
        *,
        pod_token: str | None = None,
    ) -> None:
        token = pod_token or os.environ.get("POD_TOKEN", "")
        if not token:
            raise RuntimeError(
                "POD_TOKEN missing — Coordinator was not launched by Trenni "
                "(or token env var was stripped)"
            )
        self._base = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self._base,
            timeout=30.0,
            headers={"Authorization": f"Bearer {token}"},
        )

    def start_container(
        self,
        *,
        name: str,
        image: str,
        env: dict[str, str],
        volumes: list[str],
        command: list[str] | None = None,
        ports: list[str] | None = None,
    ) -> str:
        """Start a container in the caller's pod. Returns container_id."""
        resp = self._client.post(
            "/containers",
            json={"name": name, "image": image, "env": env,
                  "volumes": volumes, "command": command or [], "ports": ports or []},
        )
        resp.raise_for_status()
        container_id = resp.json()["container_id"]
        logger.info(f"Started container {name!r} ({container_id[:12]})")
        return container_id

    def stop_container(self, container_id: str) -> None:
        """Stop and remove a container."""
        resp = self._client.delete(f"/containers/{container_id}")
        resp.raise_for_status()

    def get_container_status(self, container_id: str) -> ContainerStatus:
        """Return the current state for a container in the caller's pod."""
        resp = self._client.get(f"/containers/{container_id}")
        resp.raise_for_status()
        return resp.json()

    def get_pod_status(self) -> PodStatus:
        """Return the authenticated pod identity and coarse pod state."""
        resp = self._client.get("/pod")
        resp.raise_for_status()
        return resp.json()

    def get_health(self) -> HealthStatus:
        """Return the unauthenticated container API health status."""
        resp = self._client.get("/health")
        resp.raise_for_status()
        return resp.json()

    def wait_for_container_ready(
        self,
        container_id: str,
        *,
        timeout_seconds: int = 60,
        poll_interval: float = 2.0,
    ) -> None:
        """Poll until the container is in 'running' state or raises TimeoutError."""
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            status = self.get_container_status(container_id)
            if status.get("state") == "running":
                return
            if status.get("state") == "exited":
                code = status.get("exit_code", -1)
                raise RuntimeError(
                    f"Container {container_id[:12]} exited with code {code} before becoming ready"
                )
            time.sleep(poll_interval)
        raise TimeoutError(
            f"Container {container_id[:12]} did not become ready within {timeout_seconds}s"
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "TrenniContainerClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
