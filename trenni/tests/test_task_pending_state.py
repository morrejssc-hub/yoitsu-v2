"""Tests for pending task state (exit job failed path) per §2.6."""
import time
from types import SimpleNamespace

from trenni.orchestrator import Orchestrator
from trenni.state import (
    TaskState,
    JobState,
    TrenniState,
    add_job_to_state,
    _check_task_exit_role,
)


def _make_orchestrator() -> Orchestrator:
    """Create an orchestrator with a fake supervisor for testing."""
    settings = SimpleNamespace(
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=0.0,
    )

    class _FakeSupervisor:
        def launch_job(self, job, on_exit=None, emit_event=None):
            return f"pod-{job.job_id[:8]}"

        def destroy_job(self, pod_id: str) -> None:
            pass

    return Orchestrator(settings, _FakeSupervisor())


def test_launch_ready_jobs_respects_bundle_concurrency_limit() -> None:
    orch = _make_orchestrator()
    orch.register_bundle_env(
        "bundle",
        {},
        scheduling={"max_concurrent_jobs": 2},
    )
    for idx in range(3):
        task_id = f"t{idx}"
        orch.state.tasks[task_id] = TaskState(
            task_id=task_id,
            goal="g",
            bundle_url="bundle",
            status="active",
            default_exit_role="worker",
        )
        add_job_to_state(
            orch.state,
            job_id=f"j{idx}",
            task_id=task_id,
            role="worker",
            bundle_url="bundle",
            workspace_repo="bundle",
            goal="g",
        )

    orch.launch_ready_jobs()

    assert orch.state.jobs["j0"].status == "active"
    assert orch.state.jobs["j1"].status == "active"
    assert orch.state.jobs["j2"].status == "pending"


def test_check_task_exit_role_returns_exit_job_id_and_pending() -> None:
    """_check_task_exit_role returns (exit_job_id, 'pending') when exit job failed."""
    state = TrenniState()
    state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="active",
        default_exit_role="evaluator",
    )
    state.tasks["t1"].jobs = ["j-eval"]
    state.jobs["j-eval"] = JobState(
        job_id="j-eval",
        task_id="t1",
        role="evaluator",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
        status="failed",
    )
    state.jobs["j-eval"]._ts_changed = time.time()

    exit_job_id, new_status = _check_task_exit_role(state, "t1", "evaluator")

    assert exit_job_id == "j-eval"
    assert new_status == "pending"
    assert state.tasks["t1"].status == "pending"


def test_check_task_exit_role_returns_exit_job_id_and_completed() -> None:
    """_check_task_exit_role returns (exit_job_id, 'completed') when exit job completed."""
    state = TrenniState()
    state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="active",
        default_exit_role="evaluator",
    )
    state.tasks["t1"].jobs = ["j-eval"]
    state.jobs["j-eval"] = JobState(
        job_id="j-eval",
        task_id="t1",
        role="evaluator",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
        status="completed",
    )
    state.jobs["j-eval"]._ts_changed = time.time()

    exit_job_id, new_status = _check_task_exit_role(state, "t1", "evaluator")

    assert exit_job_id == "j-eval"
    assert new_status == "completed"
    assert state.tasks["t1"].status == "completed"


def test_check_task_exit_role_no_change_when_no_terminal_exit_job() -> None:
    """_check_task_exit_role returns (None, None) when no terminal exit job."""
    state = TrenniState()
    state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="active",
        default_exit_role="evaluator",
    )
    state.tasks["t1"].jobs = ["j-eval"]
    state.jobs["j-eval"] = JobState(
        job_id="j-eval",
        task_id="t1",
        role="evaluator",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
        status="active",  # not terminal
    )

    exit_job_id, new_status = _check_task_exit_role(state, "t1", "evaluator")

    assert exit_job_id is None
    assert new_status is None
    assert state.tasks["t1"].status == "active"


def test_check_task_exit_role_skips_already_pending_task() -> None:
    """_check_task_exit_role returns (None, None) when task is already pending."""
    state = TrenniState()
    state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="pending",  # already pending
        default_exit_role="evaluator",
    )
    state.tasks["t1"].jobs = ["j-eval"]
    state.jobs["j-eval"] = JobState(
        job_id="j-eval",
        task_id="t1",
        role="evaluator",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
        status="failed",
    )
    state.jobs["j-eval"]._ts_changed = time.time()

    exit_job_id, new_status = _check_task_exit_role(state, "t1", "evaluator")

    assert exit_job_id is None
    assert new_status is None
    # Status remains pending (no change)
    assert state.tasks["t1"].status == "pending"


def test_launch_ready_jobs_skips_exit_job_failed_pending_tasks() -> None:
    """launch_ready_jobs must not launch jobs for tasks in exit-job-failed pending state.

    Per §2.6: pending has two cases:
    - Initial pending (task created, no active job): allow launch
    - Exit-job-failed pending (exit role job failed): stop scheduling
    """
    orch = _make_orchestrator()

    # Create a pending task with a failed exit job (exit-job-failed pending)
    orch.state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="pending",  # exit job failed path
        default_exit_role="evaluator",
    )
    orch.state.tasks["t1"].jobs = ["j-eval"]

    # Create the failed exit job
    exit_job = JobState(
        job_id="j-eval",
        task_id="t1",
        role="evaluator",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
        status="failed",
    )
    exit_job._ts_changed = time.time()
    orch.state.jobs["j-eval"] = exit_job

    # Add a pending job that would normally be launched
    job = add_job_to_state(
        orch.state,
        job_id="j-worker",
        task_id="t1",
        role="worker",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
    )

    orch.launch_ready_jobs()

    # Job should not be launched (status stays pending)
    assert job.status == "pending"
    # No emissions for launching
    emissions = orch.drain_emissions()
    assert len(emissions) == 0


def test_emit_pending_task_pending_emits_event() -> None:
    """emit_pending_task_pending emits orchestrator.task.pending event."""
    orch = _make_orchestrator()

    # Create a task with failed exit job
    orch.state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="pending",  # set by _check_task_exit_role
        default_exit_role="evaluator",
    )
    orch.state.tasks["t1"].jobs = ["j-eval"]

    job = JobState(
        job_id="j-eval",
        task_id="t1",
        role="evaluator",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
        status="failed",
    )
    job._ts_changed = time.time()
    orch.state.jobs["j-eval"] = job

    # Emit pending event
    orch.emit_pending_task_pending()

    emissions = orch.drain_emissions()
    assert len(emissions) == 1
    event_type, data = emissions[0]
    assert event_type == "orchestrator.task.pending"
    assert data["task_id"] == "t1"
    assert data["exit_job_id"] == "j-eval"
    assert data["reason"] == "exit_failed"


def test_emit_pending_task_pending_skips_already_emitted() -> None:
    """emit_pending_task_pending must not emit duplicate events."""
    orch = _make_orchestrator()

    # Create a pending task and mark as already emitted
    orch.state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="pending",
        default_exit_role="evaluator",
    )
    orch.state.tasks["t1"].jobs = ["j-eval"]
    orch.state.jobs["j-eval"] = JobState(
        job_id="j-eval",
        task_id="t1",
        role="evaluator",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
        status="failed",
    )
    orch.state.jobs["j-eval"]._ts_changed = time.time()
    orch._emitted_task_pending.add("t1")

    # Emit pending event - should be skipped
    orch.emit_pending_task_pending()

    emissions = orch.drain_emissions()
    assert len(emissions) == 0


def test_emit_pending_task_terminals_includes_exit_job_id() -> None:
    """emit_pending_task_terminals includes exit_job_id in completed/failed events."""
    orch = _make_orchestrator()

    # Create a completed task
    orch.state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="completed",
        default_exit_role="evaluator",
    )
    orch.state.tasks["t1"].jobs = ["j-eval"]
    orch.state.jobs["j-eval"] = JobState(
        job_id="j-eval",
        task_id="t1",
        role="evaluator",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
        status="completed",
    )
    orch.state.jobs["j-eval"]._ts_changed = time.time()

    orch.emit_pending_task_terminals()

    emissions = orch.drain_emissions()
    assert len(emissions) == 1
    event_type, data = emissions[0]
    assert event_type == "orchestrator.task.completed"
    assert data["task_id"] == "t1"
    assert data["exit_job_id"] == "j-eval"


def test_find_exit_job_id_with_status_filter() -> None:
    """_find_exit_job_id can filter by status to find failed exit jobs."""
    orch = _make_orchestrator()

    orch.state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="pending",
        default_exit_role="evaluator",
    )
    orch.state.tasks["t1"].jobs = ["j-eval-completed", "j-eval-failed"]

    # Two exit jobs: one completed, one failed
    job_completed = JobState(
        job_id="j-eval-completed",
        task_id="t1",
        role="evaluator",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
        status="completed",
    )
    job_completed._ts_changed = 1000.0
    orch.state.jobs["j-eval-completed"] = job_completed

    job_failed = JobState(
        job_id="j-eval-failed",
        task_id="t1",
        role="evaluator",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
        status="failed",
    )
    job_failed._ts_changed = 2000.0
    orch.state.jobs["j-eval-failed"] = job_failed

    task = orch.state.tasks["t1"]

    # Without filter: returns earliest (completed)
    exit_job_id = orch._find_exit_job_id(task)
    assert exit_job_id == "j-eval-completed"

    # With failed filter: returns failed one
    exit_job_id_failed = orch._find_exit_job_id(task, status_filter="failed")
    assert exit_job_id_failed == "j-eval-failed"


def test_initial_pending_allows_launch() -> None:
    """Initial pending (task created, no failed exit job) should allow job launch.

    Per §2.6: pending is an active sub-state with two cases:
    - Initial pending: task created but no job active yet → allow first job launch
    - Exit-job-failed pending: exit role job failed → stop scheduling
    """
    orch = _make_orchestrator()

    # Create an initial pending task (no failed exit job)
    orch.state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="pending",  # initial pending, not exit-job-failed
        default_exit_role="evaluator",
    )

    # Create a pending job
    job = add_job_to_state(
        orch.state,
        job_id="j-worker",
        task_id="t1",
        role="worker",
        bundle_url="b",
        workspace_repo="b",
        goal="g",
    )

    orch.launch_ready_jobs()

    # Initial pending allows launch → job becomes active
    assert job.status == "active"
    assert job.pod_id is not None


def test_serialize_deserialize_includes_emitted_task_pending() -> None:
    """serialize_state and deserialize_state handle _emitted_task_pending."""
    orch = _make_orchestrator()
    orch._emitted_task_pending.add("t1")
    orch._emitted_task_pending.add("t2")

    state_dict = orch.serialize_state()
    assert "emitted_task_pending" in state_dict
    assert set(state_dict["emitted_task_pending"]) == {"t1", "t2"}

    # Deserialize into a new orchestrator
    orch2 = _make_orchestrator()
    orch2.deserialize_state(state_dict)

    assert orch2._emitted_task_pending == {"t1", "t2"}


def test_replay_tracks_pending_events() -> None:
    """replay tracks orchestrator.task.pending events in _emitted_task_pending."""
    orch = _make_orchestrator()

    events = [
        {
            "id": "e1",
            "type": "orchestrator.task.pending",
            "ts": "2026-01-01T00:00:00+00:00",
            "data": {"task_id": "t1", "exit_job_id": "j1", "reason": "exit_failed"},
        },
        {
            "id": "e2",
            "type": "orchestrator.task.pending",
            "ts": "2026-01-01T00:00:01+00:00",
            "data": {"task_id": "t2", "exit_job_id": "j2", "reason": "exit_failed"},
        },
    ]

    orch.replay(events)

    assert "t1" in orch._emitted_task_pending
    assert "t2" in orch._emitted_task_pending
