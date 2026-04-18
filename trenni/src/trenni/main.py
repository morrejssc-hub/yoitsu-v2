"""Trenni entry point: starts the Container API server + task manager loop."""

from __future__ import annotations

import sys
import threading

import uvicorn
from loguru import logger

from trenni.container_api import app, init as init_container_api
from trenni.control_plane import ControlPlane
from trenni.job_manager import JobManager
from trenni.settings import TrenniSettings
from trenni.task_manager import TaskManager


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

    job_manager = JobManager(
        pasloe_url=settings.pasloe_url,
        trenni_url=_runtime_api_url(settings),
        coordinator_image=settings.coordinator_image,
        agent_image=settings.agent_image,
    )

    task_manager = TaskManager(settings, job_manager)
    control_plane = ControlPlane(settings, task_manager)

    # Wire the container API to the ControlPlane façade. All forwarding to
    # TaskManager (policy) and JobManager (runtime) flows through that layer.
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
