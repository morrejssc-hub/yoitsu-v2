"""Tests for stall detection (scan_stalled_tasks) and recovery (recover_stalled_task)."""
import time
from types import SimpleNamespace

from trenni.orchestrator import Orchestrator
from trenni.state import add_job_to_state, TaskState


class _FakeSupervisor:
    pass


def _settings():
    return SimpleNamespace(
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
    )


def _make_orch_with_stalled_task(
    *,
    last_activity_offset: float = -400.0,
    task_status: str = "active",
    add_pending_job: bool = False,
) -> Orchestrator:
    """Helper: active task with all jobs terminal and last activity in the past."""
    orch = Orchestrator(_settings(), _FakeSupervisor())
    task_id = "task-stalled"
    orch.state.tasks[task_id] = TaskState(
        task_id=task_id,
        goal="do work",
        bundle_url="git@example.com/bundle.git",
        status=task_status,
        last_job_activity_ts=time.time() + last_activity_offset,
    )
    job_id = "job-done"
    add_job_to_state(
        orch.state,
        job_id=job_id,
        task_id=task_id,
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/bundle.git",
        goal="do work",
    )
    orch.state.jobs[job_id].status = "completed" if not add_pending_job else "pending"
    orch.state.tasks[task_id].jobs.append(job_id)
    return orch


def test_scan_stalled_tasks_detects_idle_task() -> None:
    orch = _make_orch_with_stalled_task(last_activity_offset=-400.0)
    result = orch.scan_stalled_tasks(time.time(), timeout=300.0)
    assert result == ["task-stalled"]


def test_scan_stalled_tasks_ignores_pending_job() -> None:
    orch = _make_orch_with_stalled_task(last_activity_offset=-400.0, add_pending_job=True)
    result = orch.scan_stalled_tasks(time.time(), timeout=300.0)
    assert result == []


def test_scan_stalled_tasks_ignores_non_active_task() -> None:
    orch = _make_orch_with_stalled_task(
        last_activity_offset=-400.0, task_status="completed"
    )
    result = orch.scan_stalled_tasks(time.time(), timeout=300.0)
    assert result == []


def test_scan_stalled_tasks_respects_timeout() -> None:
    orch = _make_orch_with_stalled_task(last_activity_offset=-100.0)
    result = orch.scan_stalled_tasks(time.time(), timeout=300.0)
    assert result == []


def test_scan_stalled_tasks_ignores_zero_activity_ts() -> None:
    """Tasks with last_job_activity_ts==0 are not considered stalled (never had a job)."""
    orch = _make_orch_with_stalled_task(last_activity_offset=-400.0)
    orch.state.tasks["task-stalled"].last_job_activity_ts = 0.0
    result = orch.scan_stalled_tasks(time.time(), timeout=300.0)
    assert result == []


def test_recover_stalled_task_diagnostic_only_when_no_exit_role() -> None:
    """Without a default_exit_role, action must be diagnostic_only."""
    orch = _make_orch_with_stalled_task(last_activity_offset=-400.0)
    orch.state.tasks["task-stalled"].default_exit_role = ""
    orch.recover_stalled_task("task-stalled")
    emissions = orch.drain_emissions()
    assert len(emissions) == 1
    event_type, data = emissions[0]
    assert event_type == "orchestrator.task.stall_recovered"
    assert data["task_id"] == "task-stalled"
    assert data["action"] == "diagnostic_only"


def test_recover_stalled_task_no_duplicate() -> None:
    """recover_stalled_task must not fire twice for the same task."""
    orch = _make_orch_with_stalled_task(last_activity_offset=-400.0)
    orch.recover_stalled_task("task-stalled")
    orch.drain_emissions()
    # Task is still active — but _stall_recovered should block re-trigger
    result = orch.scan_stalled_tasks(time.time(), timeout=300.0)
    assert result == []


def test_last_job_activity_ts_updated_by_apply() -> None:
    """state.apply() must update last_job_activity_ts on job activity events."""
    from trenni.state import apply, TrenniState, TaskState

    state = TrenniState()
    state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="active",
    )
    event = {
        "id": "e1",
        "type": "supervisor.job.launched",
        "ts": "2026-04-19T12:00:00+00:00",
        "data": {"job_id": "j1", "task_id": "t1", "pod_id": "p1", "role": "worker"},
    }
    apply(state, event)
    assert state.tasks["t1"].last_job_activity_ts > 0.0
