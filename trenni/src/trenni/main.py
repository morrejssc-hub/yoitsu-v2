"""Trenni entry point: starts the Container API server + orchestrator loop."""

from __future__ import annotations

import sys
import threading

import uvicorn
from loguru import logger

from trenni.container_api import app, init as init_container_api
from trenni.control_plane import ControlPlane
from trenni.orchestrator import Orchestrator
from trenni.runtime_podman_cli import PodmanCliRuntime
from trenni.settings import TrenniSettings
from trenni.supervisor import Supervisor


def _runtime_api_url(settings: TrenniSettings) -> str:
    """Return the API base URL containers inside the pod should use."""
    host = settings.api_host
    if host in {"0.0.0.0", "::"}:
        host = "127.0.0.1"
    return f"http://{host}:{settings.api_port}"


def main() -> None:
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<level>{level:<8}</level> {message}")

    settings = TrenniSettings()

    runtime = PodmanCliRuntime(podman_socket=settings.podman_socket)
    supervisor = Supervisor(
        pasloe_url=settings.pasloe_url,
        trenni_url=_runtime_api_url(settings),
        runtime=runtime,
        coordinator_image=settings.coordinator_image,
        agent_image=settings.agent_image,
        default_llm_model=settings.runner_llm_model,
        default_llm_base=settings.runner_llm_base,
    )

    orchestrator = Orchestrator(settings, supervisor)
    control_plane = ControlPlane(settings, orchestrator)

    # Wire the container API to the ControlPlane façade. All forwarding to
    # Orchestrator (policy) and Supervisor (runtime) flows through that layer.
    init_container_api(control_plane)

    # Run the control plane in a background thread.
    t = threading.Thread(target=control_plane.run, daemon=True, name="control_plane")
    t.start()

    logger.info(f"Trenni Container API listening on {settings.api_host}:{settings.api_port}")
    uvicorn.run(
        app,
        host=settings.api_host,
        port=settings.api_port,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
