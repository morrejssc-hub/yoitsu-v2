"""FastAPI container primitives API for Trenni.

Called by Coordinator containers to dynamically start/stop/inspect
other containers (Agent, Sidecar) within their Pod.

Authn model: each pod is issued a random bearer token at create time
(see JobManager._issue_pod_token). Coordinator presents it via the
Authorization header; the dependency below reverse-resolves it to
pod_id, so pod_id never appears in request URLs.
"""

from __future__ import annotations

import fnmatch
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

# Injected at startup by main.py.
_job_manager = None
_task_manager_state = None

app = FastAPI(title="Trenni Container API", version="2.0")


def init(job_manager: Any, task_manager_state: Any) -> None:
    global _job_manager, _task_manager_state
    _job_manager = job_manager
    _task_manager_state = task_manager_state


def require_pod(authorization: str | None = Header(default=None)) -> str:
    """Dependency: resolve Bearer token to pod_id, raise 401 on miss."""
    if _job_manager is None:
        raise HTTPException(503, "Container API not initialized")
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Missing Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    pod_id = _job_manager.resolve_pod_by_token(token)
    if pod_id is None:
        raise HTTPException(401, "Invalid or expired pod token")
    return pod_id


class StartContainerRequest(BaseModel):
    name: str
    image: str
    env: dict[str, str] = {}
    volumes: list[str] = []
    command: list[str] = []
    ports: list[str] = []


class StartContainerResponse(BaseModel):
    container_id: str


class ContainerStatusResponse(BaseModel):
    state: str
    exit_code: int | None = None


@app.post("/containers", response_model=StartContainerResponse, status_code=201)
async def start_container(
    body: StartContainerRequest,
    pod_id: str = Depends(require_pod),
) -> StartContainerResponse:
    """Start a container in the caller's pod (resolved from bearer token)."""
    _check_image_allowed(pod_id, body.image)

    try:
        container_id = _job_manager.start_container_in_pod(
            pod_id,
            name=body.name,
            image=body.image,
            env=body.env,
            volumes=body.volumes,
            command=body.command,
            ports=body.ports,
        )
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc

    return StartContainerResponse(container_id=container_id)


@app.delete("/containers/{container_id}", status_code=200)
async def stop_container(
    container_id: str,
    pod_id: str = Depends(require_pod),
) -> dict:
    try:
        _job_manager.stop_container(pod_id, container_id)
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc
    return {"ok": True}


@app.get("/containers/{container_id}", response_model=ContainerStatusResponse)
async def get_container_status(
    container_id: str,
    pod_id: str = Depends(require_pod),
) -> ContainerStatusResponse:
    status = _job_manager.get_container_status(pod_id, container_id)
    return ContainerStatusResponse(
        state=status.get("state", "unknown"),
        exit_code=status.get("exit_code"),
    )


@app.get("/health")
async def health() -> dict[str, str]:
    """Health check endpoint (unauthenticated)."""
    return {"status": "ok"}


@app.get("/pod")
async def get_pod_status(pod_id: str = Depends(require_pod)) -> dict:
    return {"pod_id": pod_id, "state": "running"}


def _check_image_allowed(pod_id: str, image: str) -> None:
    """Phase 2: enforce bundle envelope.allowed_images.

    In Phase 1 this is a no-op (all images allowed). In Phase 2 it reads
    the allowed_images list from the job's bundle envelope and rejects
    images that don't match any glob pattern.
    """
    if _task_manager_state is None:
        return

    # Find the job for this pod
    job = next(
        (j for j in _task_manager_state.jobs.values() if j.pod_id == pod_id),
        None,
    )
    if job is None:
        return  # Unknown pod — let it through (no bundle context)

    # Phase 2 TODO: load bundle_yaml for job.bundle_url and check envelope.
    # For now: skip enforcement (Phase 1 allows all images for known pods).
    allowed: list[str] = []
    if not allowed:
        return

    if not any(fnmatch.fnmatch(image, pattern) for pattern in allowed):
        raise HTTPException(
            403, f"Image {image!r} is not in the bundle's allowed_images list"
        )
