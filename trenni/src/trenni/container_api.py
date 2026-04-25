"""FastAPI container primitives API for Trenni.

Called by Coordinator containers to dynamically start/stop/inspect other
containers (Agent, Sidecar) within their Pod.

Layering: the API depends only on ControlPlane. All routing to Orchestrator
(policy) and Supervisor (runtime) happens inside ControlPlane — the HTTP
surface never reaches into lower layers directly.

Authn: each pod is issued a random bearer token at create time. Coordinator
presents it via the Authorization header; the dependency below reverse-
resolves it through ControlPlane, so pod_id never appears in request URLs.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

_control_plane: Any = None

app = FastAPI(title="Trenni Container API", version="2.0")


def init(control_plane: Any) -> None:
    global _control_plane
    _control_plane = control_plane


def require_pod(authorization: str | None = Header(default=None)) -> str:
    """Dependency: resolve Bearer token to pod_id, raise 401 on miss."""
    if _control_plane is None:
        raise HTTPException(503, "Container API not initialized")
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Missing Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    pod_id = _control_plane.resolve_pod_by_token(token)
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
    try:
        container_id = _control_plane.start_container_in_pod(
            pod_id,
            name=body.name,
            image=body.image,
            env=body.env,
            volumes=body.volumes,
            command=body.command,
            ports=body.ports,
        )
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc

    return StartContainerResponse(container_id=container_id)


@app.delete("/containers/{container_id}", status_code=200)
async def stop_container(
    container_id: str,
    pod_id: str = Depends(require_pod),
) -> dict:
    try:
        _control_plane.stop_container(pod_id, container_id)
    except Exception as exc:
        raise HTTPException(500, str(exc)) from exc
    return {"ok": True}


@app.get("/containers/{container_id}", response_model=ContainerStatusResponse)
async def get_container_status(
    container_id: str,
    pod_id: str = Depends(require_pod),
) -> ContainerStatusResponse:
    status = _control_plane.get_container_status(pod_id, container_id)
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


# ---------------------------------------------------------------------------
# Lifecycle control (operator-facing, no pod token required)
# ---------------------------------------------------------------------------

@app.post("/lifecycle/pause")
async def lifecycle_pause(reason: str = "manual_pause") -> dict:
    if _control_plane is None:
        raise HTTPException(503, "ControlPlane not initialized")
    _control_plane.pause(reason=reason)
    return {"paused": True, "reason": reason}


@app.post("/lifecycle/resume")
async def lifecycle_resume(reason: str = "manual_resume") -> dict:
    if _control_plane is None:
        raise HTTPException(503, "ControlPlane not initialized")
    _control_plane.resume(reason=reason)
    return {"paused": False, "reason": reason}


@app.get("/lifecycle/status")
async def lifecycle_status() -> dict:
    if _control_plane is None:
        raise HTTPException(503, "ControlPlane not initialized")
    return {"paused": _control_plane.is_paused}


@app.get("/evolution/state")
async def evolution_state() -> dict:
    if _control_plane is None:
        raise HTTPException(503, "ControlPlane not initialized")
    return _control_plane.get_evolution_state()
