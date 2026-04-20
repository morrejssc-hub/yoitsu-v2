from types import SimpleNamespace

from trenni.orchestrator import Orchestrator
from trenni.state import TaskState, add_job_to_state


class _FakeSupervisor:
    pass


def _new_orchestrator():
    settings = SimpleNamespace(
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
    )
    return Orchestrator(settings, _FakeSupervisor())


def test_trigger_carries_workspace_repo() -> None:
    sup = _new_orchestrator()
    sup._handle_trigger(
        {
            "task_id": "task-1",
            "goal": "do work",
            "bundle_url": "git@example.com/bundle.git",
            "workspace_repo": "git@example.com/target.git",
            "role": "worker",
        }
    )
    assert len(sup.state.jobs) == 1
    job = next(iter(sup.state.jobs.values()))
    assert job.workspace_repo == "git@example.com/target.git"


def test_trigger_defaults_workspace_repo_to_bundle() -> None:
    sup = _new_orchestrator()
    sup._handle_trigger(
        {
            "task_id": "task-1",
            "goal": "do work",
            "bundle_url": "git@example.com/bundle.git",
            "role": "worker",
        }
    )
    job = next(iter(sup.state.jobs.values()))
    assert job.workspace_repo == "git@example.com/bundle.git"


def test_spawn_inherits_parent_workspace_repo() -> None:
    sup = _new_orchestrator()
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
        workspace_repo="git@example.com/target.git",
        goal="p",
    )

    sup._handle_job_requested(
        {
            "job_id": "job-parent",
            "jobs": [{"role": "worker", "sub_goal": "child"}],
        }
    )

    children = [j for jid, j in sup.state.jobs.items() if jid != "job-parent"]
    assert len(children) == 1
    assert children[0].workspace_repo == "git@example.com/target.git"
