from types import SimpleNamespace

from trenni.orchestrator import Orchestrator
from trenni.state import TaskState, add_job_to_state


class _FakeSupervisor:
    def __init__(self) -> None:
        self.destroyed: list[str] = []

    def destroy_job(self, pod_id: str) -> None:
        self.destroyed.append(pod_id)


def _new_orchestrator():
    settings = SimpleNamespace(
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=0.0,
    )
    supervisor = _FakeSupervisor()
    return Orchestrator(settings, supervisor), supervisor


def _setup_job(sup: Orchestrator, job_id: str = "job-1", pod_id: str = "yoitsu-job-1") -> None:
    sup.state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="do work",
        bundle_url="git@example.com/bundle.git",
    )
    add_job_to_state(
        sup.state,
        job_id=job_id,
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/target.git",
        goal="do work",
    ).pod_id = pod_id


def test_clean_exit_after_runtime_completed_does_not_emit_crash() -> None:
    sup, supervisor = _new_orchestrator()
    _setup_job(sup)

    event_types = {"agent.job.completed", "coordinator.job.completed"}
    sup.handle_backfill_result("job-1", event_types, 0)

    assert sup.drain_emissions() == []
    assert supervisor.destroyed == ["yoitsu-job-1"]


def test_nonzero_exit_after_runtime_completed_emits_crash_diagnostic() -> None:
    sup, supervisor = _new_orchestrator()
    _setup_job(sup)

    event_types = {"agent.job.completed", "coordinator.job.completed"}
    sup.handle_backfill_result("job-1", event_types, 137)

    assert sup.drain_emissions() == [
        (
            "supervisor.job.crashed",
            {"job_id": "job-1", "pod_id": "yoitsu-job-1", "exit_code": 137},
        )
    ]
    assert supervisor.destroyed == ["yoitsu-job-1"]


def test_exit_without_terminal_event_emits_supervisor_job_failed() -> None:
    sup, supervisor = _new_orchestrator()
    _setup_job(sup)

    sup.handle_backfill_result("job-1", set(), 1)

    emissions = sup.drain_emissions()
    assert len(emissions) == 1
    etype, data = emissions[0]
    assert etype == "supervisor.job.failed"
    assert data["job_id"] == "job-1"
    assert "pod_exited_without_terminal_event" in data["reason"]
    assert supervisor.destroyed == ["yoitsu-job-1"]


def test_pending_backfill_jobs_respects_window() -> None:
    import time
    sup, _ = _new_orchestrator()
    _setup_job(sup)

    sup._pod_exit_times["job-1"] = (time.monotonic(), 0)

    # Window not elapsed yet
    assert sup.pending_backfill_jobs(time.monotonic(), window=30.0) == []

    # Window elapsed
    past_time = time.monotonic() - 60.0
    sup._pod_exit_times["job-1"] = (past_time, 0)
    pending = sup.pending_backfill_jobs(time.monotonic(), window=30.0)
    assert len(pending) == 1
    assert pending[0][0] == "job-1"
