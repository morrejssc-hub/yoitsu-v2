from types import SimpleNamespace

from trenni import task_manager as task_manager_mod
from trenni.state import TaskState, add_job_to_state


class _FakePasloeClient:
    def __init__(self, *_: object, **__: object) -> None:
        self.events: list[tuple[str, dict]] = []
        self.job_events: dict[str, list[dict]] = {}

    def append_event(self, event_type: str, *, data: dict) -> str:
        self.events.append((event_type, data))
        return "evt-1"

    def poll_events(self, *, cursor: str | None = None, limit: int = 100) -> tuple[list[dict], str | None]:
        return [], cursor

    def query_job_events(self, job_id: str) -> list[dict]:
        return self.job_events.get(job_id, [])

    def register_source(self, *, metadata: dict | None = None) -> None:
        return None


class _FakeJobManager:
    def __init__(self) -> None:
        self.destroyed: list[str] = []

    def destroy_job(self, pod_id: str) -> None:
        self.destroyed.append(pod_id)


def _new_task_manager(monkeypatch):
    monkeypatch.setattr(task_manager_mod, "PasloeClient", _FakePasloeClient)
    settings = SimpleNamespace(
        pasloe_url="http://pasloe:8080",
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=0.0,
    )
    job_manager = _FakeJobManager()
    return task_manager_mod.TaskManager(settings, job_manager), job_manager


def test_clean_exit_after_runtime_completed_does_not_emit_crash(monkeypatch) -> None:
    sup, job_manager = _new_task_manager(monkeypatch)
    sup.state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="do work",
        bundle_url="git@example.com/bundle.git",
    )
    add_job_to_state(
        sup.state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        target_repo="git@example.com/target.git",
        goal="do work",
    ).pod_id = "yoitsu-job-1"
    sup._pasloe.job_events["job-1"] = [
        {"event_type": "agent.job.completed"},
        {"event_type": "runtime.job.completed"},
    ]
    sup._on_pod_exit("yoitsu-job-1", "job-1", 0)

    sup._backfill_supervisor_terminals()

    assert sup._pasloe.events == []
    assert job_manager.destroyed == ["yoitsu-job-1"]


def test_nonzero_exit_after_runtime_completed_emits_crash_diagnostic(monkeypatch) -> None:
    sup, job_manager = _new_task_manager(monkeypatch)
    sup.state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="do work",
        bundle_url="git@example.com/bundle.git",
    )
    add_job_to_state(
        sup.state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        target_repo="git@example.com/target.git",
        goal="do work",
    ).pod_id = "yoitsu-job-1"
    sup._pasloe.job_events["job-1"] = [
        {"event_type": "agent.job.completed"},
        {"event_type": "runtime.job.completed"},
    ]
    sup._on_pod_exit("yoitsu-job-1", "job-1", 137)

    sup._backfill_supervisor_terminals()

    assert sup._pasloe.events == [
        (
            "supervisor.coordinator_post_completion_crash",
            {"job_id": "job-1", "pod_id": "yoitsu-job-1", "exit_code": "137"},
        )
    ]
    assert job_manager.destroyed == ["yoitsu-job-1"]
