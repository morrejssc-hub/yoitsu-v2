import asyncio
import sys
import types

sys.modules.setdefault("uvicorn", types.SimpleNamespace(run=lambda *args, **kwargs: None))

import monitor.app as app_module


class FakeProxy:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def get(self, path: str, params: dict) -> dict:
        self.calls.append((path, params))
        return {"path": path, "params": params}


def test_api_tasks_forwards_extended_filters() -> None:
    proxy = FakeProxy()
    app_module._proxy = proxy

    response = asyncio.run(app_module.api_tasks(
        task_id="task-1",
        state="failed",
        since="2026-04-21T00:00:00Z",
        until="2026-04-21T01:00:00Z",
        limit=44,
    ))

    assert response["path"] == "/tasks"
    assert proxy.calls == [(
        "/tasks",
        {
            "task_id": "task-1",
            "state": "failed",
            "since": "2026-04-21T00:00:00Z",
            "until": "2026-04-21T01:00:00Z",
            "limit": 44,
        },
    )]


def test_api_jobs_forwards_all_supported_filters() -> None:
    proxy = FakeProxy()
    app_module._proxy = proxy

    response = asyncio.run(app_module.api_jobs(
        job_id="job-1",
        task_id="task-1",
        role="resolver",
        layer="agent",
        state="running",
        since="2026-04-21T00:00:00Z",
        until="2026-04-21T01:00:00Z",
        limit=77,
    ))

    assert response["path"] == "/jobs"
    assert proxy.calls == [(
        "/jobs",
        {
            "job_id": "job-1",
            "task_id": "task-1",
            "role": "resolver",
            "layer": "agent",
            "state": "running",
            "since": "2026-04-21T00:00:00Z",
            "until": "2026-04-21T01:00:00Z",
            "limit": 77,
        },
    )]


def test_api_events_forwards_type_and_reverse() -> None:
    proxy = FakeProxy()
    app_module._proxy = proxy

    response = asyncio.run(app_module.api_events(
        type="agent.tool.called",
        job_id="job-2",
        type_prefix="agent.tool",
        since="2026-04-21T00:00:00Z",
        cursor="cursor-1",
        limit=25,
        reverse=True,
    ))

    assert response["path"] == "/events"
    assert proxy.calls == [(
        "/events",
        {
            "type": "agent.tool.called",
            "job_id": "job-2",
            "type_prefix": "agent.tool",
            "since": "2026-04-21T00:00:00Z",
            "cursor": "cursor-1",
            "limit": 25,
            "reverse": True,
        },
    )]


def test_api_observations_forwards_filters() -> None:
    proxy = FakeProxy()
    app_module._proxy = proxy

    response = asyncio.run(app_module.api_observations(
        job_id="job-3",
        analyzer_name="lint",
        state="result",
        limit=12,
    ))

    assert response["path"] == "/observations"
    assert proxy.calls == [(
        "/observations",
        {
            "job_id": "job-3",
            "analyzer_name": "lint",
            "state": "result",
            "limit": 12,
        },
    )]


def test_api_job_stats_forwards_supported_filters() -> None:
    proxy = FakeProxy()
    app_module._proxy = proxy

    response = asyncio.run(app_module.api_job_stats(
        since="2026-04-21T00:00:00Z",
        role="planner",
    ))

    assert response["path"] == "/jobs/stats"
    assert proxy.calls == [(
        "/jobs/stats",
        {
            "since": "2026-04-21T00:00:00Z",
            "role": "planner",
        },
    )]
