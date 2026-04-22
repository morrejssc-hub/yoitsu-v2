"""Yoitsu Monitor — FastAPI app with SSE stream + Pasloe proxy."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from monitor.broadcaster import Broadcaster
from monitor.proxy import PasloeProxy
from monitor.settings import settings

logger = logging.getLogger(__name__)

_broadcaster: Broadcaster | None = None
_proxy: PasloeProxy | None = None

STATIC_DIR = Path(__file__).parent.parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _broadcaster, _proxy
    _broadcaster = Broadcaster(settings.pasloe_url)
    _proxy = PasloeProxy(settings.pasloe_url)
    await _broadcaster.start()
    logger.info("Monitor started (pasloe=%s)", settings.pasloe_url)
    yield
    await _broadcaster.stop()
    await _proxy.aclose()


app = FastAPI(title="Yoitsu Monitor", lifespan=lifespan)


@app.get("/stream")
async def stream(request: Request):
    assert _broadcaster is not None
    q = _broadcaster.subscribe()

    async def generator():
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=5.0)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            _broadcaster.unsubscribe(q)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/tasks")
async def api_tasks(
    task_id: str | None = None,
    state: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 200,
):
    assert _proxy is not None
    return await _proxy.get("/tasks", {
        "task_id": task_id,
        "state": state,
        "since": since,
        "until": until,
        "limit": limit,
    })


@app.get("/api/jobs")
async def api_jobs(
    job_id: str | None = None,
    task_id: str | None = None,
    role: str | None = None,
    layer: str | None = None,
    state: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 100,
):
    assert _proxy is not None
    return await _proxy.get("/jobs", {
        "job_id": job_id,
        "task_id": task_id,
        "role": role,
        "layer": layer,
        "state": state,
        "since": since,
        "until": until,
        "limit": limit,
    })


@app.get("/api/jobs/stats")
async def api_job_stats(since: str | None = None, role: str | None = None):
    assert _proxy is not None
    return await _proxy.get("/jobs/stats", {
        "since": since,
        "role": role,
    })


@app.get("/api/jobs/{job_id}/terminal")
async def api_job_terminal(job_id: str):
    assert _proxy is not None
    return await _proxy.get(f"/jobs/{job_id}/terminal", {})


@app.get("/api/events")
async def api_events(
    type: str | None = None,
    job_id: str | None = None,
    type_prefix: str | None = None,
    since: str | None = None,
    cursor: str | None = None,
    limit: int = 500,
    reverse: bool = False,
):
    assert _proxy is not None
    return await _proxy.get("/events", {
        "type": type,
        "job_id": job_id,
        "type_prefix": type_prefix,
        "since": since,
        "cursor": cursor,
        "limit": limit,
        "reverse": reverse,
    })


@app.get("/api/observations")
async def api_observations(
    job_id: str | None = None,
    analyzer_name: str | None = None,
    state: str | None = None,
    limit: int = 100,
):
    assert _proxy is not None
    return await _proxy.get("/observations", {
        "job_id": job_id,
        "analyzer_name": analyzer_name,
        "state": state,
        "limit": limit,
    })


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    uvicorn.run("monitor.app:app", host="0.0.0.0", port=settings.port, reload=False)


if __name__ == "__main__":
    main()
