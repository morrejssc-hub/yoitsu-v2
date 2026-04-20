"""Tests for exit-role based task completion (flat-task-model §2.3)."""
import time

from trenni.state import (
    apply,
    TrenniState,
    TaskState,
    JobState,
    _check_task_exit_role,
)


def _make_state_with_jobs() -> TrenniState:
    """Task with an evaluator (exit role) and a worker job."""
    state = TrenniState()
    state.tasks["t1"] = TaskState(
        task_id="t1",
        goal="g",
        bundle_url="b",
        status="active",
        default_exit_role="evaluator",
    )
    state.tasks["t1"].jobs = ["j-eval", "j-worker"]

    state.jobs["j-eval"] = JobState(
        job_id="j-eval", task_id="t1", role="evaluator",
        bundle_url="b", workspace_repo="b", goal="g",
    )
    state.jobs["j-worker"] = JobState(
        job_id="j-worker", task_id="t1", role="worker",
        bundle_url="b", workspace_repo="b", goal="g",
    )
    return state


def test_exit_role_job_completion_makes_task_completed() -> None:
    state = _make_state_with_jobs()
    state.jobs["j-eval"].status = "completed"
    state.jobs["j-eval"]._ts_changed = time.time()

    _check_task_exit_role(state, "t1", "evaluator")

    assert state.tasks["t1"].status == "completed"


def test_exit_role_job_failure_makes_task_pending() -> None:
    """Per §2.6: exit job failed → task.status = 'pending' (not 'failed')."""
    state = _make_state_with_jobs()
    state.jobs["j-eval"].status = "failed"
    state.jobs["j-eval"]._ts_changed = time.time()

    exit_job_id, new_status = _check_task_exit_role(state, "t1", "evaluator")

    assert state.tasks["t1"].status == "pending"
    assert exit_job_id == "j-eval"
    assert new_status == "pending"


def test_non_exit_role_job_failure_does_not_terminal_task() -> None:
    """Worker failure must NOT trigger task terminal — only exit role matters."""
    state = _make_state_with_jobs()
    state.jobs["j-worker"].status = "failed"
    state.jobs["j-worker"]._ts_changed = time.time()

    _check_task_exit_role(state, "t1", "evaluator")

    assert state.tasks["t1"].status == "active"


def test_exit_role_no_terminal_job_keeps_active() -> None:
    state = _make_state_with_jobs()
    state.jobs["j-eval"].status = "active"

    _check_task_exit_role(state, "t1", "evaluator")

    assert state.tasks["t1"].status == "active"


def test_earliest_terminal_exit_job_wins() -> None:
    """If two exit-role jobs are terminal, the earliest determines task status."""
    state = _make_state_with_jobs()
    state.tasks["t1"].jobs = ["j-eval", "j-eval2"]
    state.jobs["j-eval2"] = JobState(
        job_id="j-eval2", task_id="t1", role="evaluator",
        bundle_url="b", workspace_repo="b", goal="g",
    )
    # j-eval2 failed but later; j-eval completed earlier
    state.jobs["j-eval"].status = "completed"
    state.jobs["j-eval"]._ts_changed = 1000.0
    state.jobs["j-eval2"].status = "failed"
    state.jobs["j-eval2"]._ts_changed = 2000.0

    _check_task_exit_role(state, "t1", "evaluator")

    assert state.tasks["t1"].status == "completed"


def test_terminal_task_not_affected_by_later_calls() -> None:
    """Once task is completed/failed, subsequent calls are no-ops."""
    state = _make_state_with_jobs()
    state.jobs["j-eval"].status = "completed"
    state.jobs["j-eval"]._ts_changed = time.time()

    _check_task_exit_role(state, "t1", "evaluator")
    assert state.tasks["t1"].status == "completed"

    # Simulate a later failed exit job
    state.jobs["j-eval"].status = "failed"
    state.jobs["j-eval"]._ts_changed = time.time() + 1
    _check_task_exit_role(state, "t1", "evaluator")

    assert state.tasks["t1"].status == "completed"


# --- P1-A: apply() updates default_exit_role on existing task ---

def test_apply_updates_default_exit_role_on_existing_task() -> None:
    """P1-A: orchestrator.task.created should update default_exit_role
    even when the task already exists (created earlier by trigger event)."""
    state = TrenniState()
    # Task created by trigger (no default_exit_role set → dataclass default)
    state.tasks["t1"] = TaskState(
        task_id="t1", goal="g", bundle_url="b",
    )
    assert state.tasks["t1"].default_exit_role == "evaluator"  # dataclass default

    # Now orchestrator.task.created arrives with a different exit role
    event = {
        "id": "e1",
        "type": "orchestrator.task.created",
        "ts": "2026-01-01T00:00:00+00:00",
        "data": {
            "task_id": "t1",
            "goal": "g",
            "bundle": "b",
            "default_exit_role": "verifier",
        },
    }
    apply(state, event)

    assert state.tasks["t1"].default_exit_role == "verifier"


# --- P2-A: supervisor.job.launched does not override terminal task ---

def test_launched_does_not_override_terminal_task() -> None:
    """P2-A: supervisor.job.launched must not reset a completed/failed task to active."""
    state = TrenniState()
    state.tasks["t1"] = TaskState(
        task_id="t1", goal="g", bundle_url="b", status="completed",
    )
    state.jobs["j1"] = JobState(
        job_id="j1", task_id="t1", role="worker",
        bundle_url="b", workspace_repo="b", goal="g",
        status="pending",
    )
    state.tasks["t1"].jobs = ["j1"]

    event = {
        "id": "e1",
        "type": "supervisor.job.launched",
        "ts": "2026-01-01T00:00:01+00:00",
        "data": {"job_id": "j1", "task_id": "t1", "pod_id": "p1", "role": "worker"},
    }
    apply(state, event)

    # Task must stay completed, not revert to active
    assert state.tasks["t1"].status == "completed"
    assert state.jobs["j1"].status == "active"  # job itself should still go active
