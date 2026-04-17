"""HTTP client for Trenni's container primitives API."""

from __future__ import annotations

import time

import httpx
from loguru import logger


class TrenniContainerClient:
    """Calls Trenni's POST/DELETE/GET /pods/{pod_id}/containers endpoints."""

    def __init__(self, base_url: str) -> None:
        self._base = base_url.rstrip("/")
        self._client = httpx.Client(base_url=self._base, timeout=30.0)

    def start_container(
        self,
        pod_id: str,
        *,
        name: str,
        image: str,
        env: dict[str, str],
        volumes: list[str],
        command: list[str] | None = None,
        ports: list[str] | None = None,
    ) -> str:
        """Start a container in the pod. Returns container_id."""
        resp = self._client.post(
            f"/pods/{pod_id}/containers",
            json={"name": name, "image": image, "env": env,
                  "volumes": volumes, "command": command or [], "ports": ports or []},
        )
        resp.raise_for_status()
        container_id = resp.json()["container_id"]
        logger.info(f"Started container {name!r} ({container_id[:12]}) in pod {pod_id}")
        return container_id

    def stop_container(self, pod_id: str, container_id: str) -> None:
        """Stop and remove a container."""
        resp = self._client.delete(f"/pods/{pod_id}/containers/{container_id}")
        resp.raise_for_status()

    def get_container_status(self, pod_id: str, container_id: str) -> dict:
        """Return {state: running|exited, exit_code?}."""
        resp = self._client.get(f"/pods/{pod_id}/containers/{container_id}")
        resp.raise_for_status()
        return resp.json()

    def wait_for_container_ready(
        self,
        pod_id: str,
        container_id: str,
        *,
        timeout_seconds: int = 60,
        poll_interval: float = 2.0,
    ) -> None:
        """Poll until the container is in 'running' state or raises TimeoutError."""
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            status = self.get_container_status(pod_id, container_id)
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
