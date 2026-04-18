from types import SimpleNamespace

from trenni.task_manager import TaskManager


class _FakePasloe:
    def __init__(self, pages: list[list[dict]]) -> None:
        self._pages = pages
        self._index = 0

    def poll_events(
        self,
        *,
        cursor: str | None = None,
        limit: int = 100,
        type_prefix: str | None = None,
    ) -> tuple[list[dict], str | None]:
        if self._index >= len(self._pages):
            return [], None
        page = self._pages[self._index]
        self._index += 1
        next_cursor = None if self._index >= len(self._pages) else f"cursor-{self._index}"
        return page, next_cursor

    def append_event(self, event_type: str, *, data: dict) -> str:
        return "evt-1"

    def register_source(self, *, metadata: dict | None = None) -> None:
        return None

    def query_job_events(self, job_id: str) -> list[dict]:
        return []


class _FakeJobManager:
    pass


def test_rebuild_state_preserves_root_job_identity() -> None:
    settings = SimpleNamespace(
        pasloe_url="http://pasloe:8080",
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
    )
    sup = TaskManager(settings, _FakeJobManager())
    sup._pasloe = _FakePasloe([[
        {
            "id": "evt-trigger",
            "type": "trigger.manual.received",
            "ts": "2026-01-01T00:00:00+00:00",
            "data": {
                "task_id": "task-1",
                "goal": "do work",
                "bundle_url": "git@example.com/bundle.git",
                "role": "worker",
            },
        },
        {
            "id": "evt-launched",
            "type": "supervisor.job.launched",
            "ts": "2026-01-01T00:00:01+00:00",
            "data": {
                "job_id": TaskManager._stable_id("job", "root", "task-1", "worker"),
                "task_id": "task-1",
                "pod_id": "yoitsu-job-1",
                "role": "worker",
            },
        },
        {
            "id": "evt-agent-done",
            "type": "agent.job.completed",
            "ts": "2026-01-01T00:00:02+00:00",
            "data": {
                "job_id": TaskManager._stable_id("job", "root", "task-1", "worker"),
                "task_id": "task-1",
            },
        },
        {
            "id": "evt-runtime-done",
            "type": "runtime.job.completed",
            "ts": "2026-01-01T00:00:03+00:00",
            "data": {
                "job_id": TaskManager._stable_id("job", "root", "task-1", "worker"),
                "task_id": "task-1",
            },
        },
    ]])

    sup.rebuild_state()

    job_id = TaskManager._stable_id("job", "root", "task-1", "worker")
    assert list(sup.state.jobs) == [job_id]
    assert sup.state.jobs[job_id].status == "completed"
    assert sup.state.jobs[job_id].pod_id == "yoitsu-job-1"
    assert sup.state.tasks["task-1"].jobs == [job_id]
