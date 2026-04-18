from types import SimpleNamespace

from trenni import task_manager as task_manager_mod
from trenni.state import TaskState, add_job_to_state


class _FakePasloeClient:
    def __init__(self, *_: object, **__: object) -> None:
        self.events: list[tuple[str, dict]] = []

    def append_event(self, event_type: str, *, data: dict) -> str:
        self.events.append((event_type, data))
        return "evt-1"

    def poll_events(self, *, cursor: str | None = None, limit: int = 100) -> tuple[list[dict], str | None]:
        return [], cursor

    def query_job_events(self, job_id: str) -> list[dict]:
        return []

    def register_source(self, *, metadata: dict | None = None) -> None:
        return None


class _FakeJobManager:
    pass


def _new_task_manager(monkeypatch):
    monkeypatch.setattr(task_manager_mod, "PasloeClient", _FakePasloeClient)
    settings = SimpleNamespace(
        pasloe_url="http://pasloe:8080",
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
    )
    return task_manager_mod.TaskManager(settings, _FakeJobManager())


def test_trigger_carries_target_repo(monkeypatch) -> None:
    sup = _new_task_manager(monkeypatch)
    sup._handle_trigger(
        {
            "task_id": "task-1",
            "goal": "do work",
            "bundle_url": "git@example.com/bundle.git",
            "target_repo": "git@example.com/target.git",
            "role": "worker",
        }
    )
    assert len(sup.state.jobs) == 1
    job = next(iter(sup.state.jobs.values()))
    assert job.target_repo == "git@example.com/target.git"


def test_trigger_defaults_target_repo_to_bundle(monkeypatch) -> None:
    sup = _new_task_manager(monkeypatch)
    sup._handle_trigger(
        {
            "task_id": "task-1",
            "goal": "do work",
            "bundle_url": "git@example.com/bundle.git",
            "role": "worker",
        }
    )
    job = next(iter(sup.state.jobs.values()))
    assert job.target_repo == "git@example.com/bundle.git"


def test_spawn_inherits_parent_target_repo(monkeypatch) -> None:
    sup = _new_task_manager(monkeypatch)
    sup.state.tasks["task-parent"] = TaskState(
        task_id="task-parent",
        goal="p",
        bundle_url="git@example.com/bundle.git",
    )
    add_job_to_state(
        sup.state,
        job_id="job-parent",
        task_id="task-parent",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        target_repo="git@example.com/target.git",
        goal="p",
    )

    sup._handle_spawn_request(
        {
            "job_id": "job-parent",
            "tasks": [{"goal": "child", "role": "worker"}],
        }
    )

    children = [j for jid, j in sup.state.jobs.items() if jid != "job-parent"]
    assert len(children) == 1
    assert children[0].target_repo == "git@example.com/target.git"
