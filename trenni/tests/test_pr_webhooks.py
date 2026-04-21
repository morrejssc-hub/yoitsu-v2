from __future__ import annotations

from types import SimpleNamespace

from trenni.orchestrator import Orchestrator
from trenni.state import TaskState, TrenniState, add_job_to_state, apply
from yoitsu_contracts.events import EventTypes


class _FakeSupervisor:
    pass


def _settings():
    return SimpleNamespace(
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
    )


def test_apply_records_pr_url_from_git_pr_opened() -> None:
    state = TrenniState()
    state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="Ship change",
        bundle_url="git@example.com/bundle.git",
    )
    add_job_to_state(
        state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/workspace.git",
        goal="Ship change",
    )

    apply(state, {
        "id": "evt-cap",
        "type": "coordinator.capability.completed",
        "data": {
            "job_id": "job-1",
            "task_id": "task-1",
            "name": "git.pr_opened",
            "pr_url": "https://github.com/acme/yoitsu/pull/42",
        },
    })

    assert state.jobs["job-1"].pr_url == "https://github.com/acme/yoitsu/pull/42"


def test_apply_records_pr_url_from_git_pr_opened_details_fallback() -> None:
    state = TrenniState()
    state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="Ship change",
        bundle_url="git@example.com/bundle.git",
    )
    add_job_to_state(
        state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/workspace.git",
        goal="Ship change",
    )

    apply(state, {
        "id": "evt-cap",
        "type": "coordinator.capability.completed",
        "data": {
            "job_id": "job-1",
            "task_id": "task-1",
            "name": "git.pr_opened",
            "details": {
                "action": "pr_opened",
                "pr_url": "https://github.com/acme/yoitsu/pull/99",
            },
        },
    })

    assert state.jobs["job-1"].pr_url == "https://github.com/acme/yoitsu/pull/99"


def test_ingress_pr_event_emits_update_and_completes_task() -> None:
    orch = Orchestrator(_settings(), _FakeSupervisor())
    orch.state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="Ship change",
        bundle_url="git@example.com/bundle.git",
        status="active",
    )
    add_job_to_state(
        orch.state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/workspace.git",
        goal="Ship change",
    )

    orch.process_events([
        {
            "id": "evt-cap",
            "type": "coordinator.capability.completed",
            "data": {
                "job_id": "job-1",
                "task_id": "task-1",
                "name": "git.pr_opened",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
            },
        },
        {
            "id": "evt-webhook",
            "type": EventTypes.INGRESS_GITHUB_RECEIVED,
            "data": {
                "kind": "pr_merged",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
                "head_sha": "abc123",
            },
        },
    ])

    assert orch.state.tasks["task-1"].status == "completed"
    assert orch.drain_emissions() == [
        (
            EventTypes.ORCHESTRATOR_PR_UPDATED,
            {
                "job_id": "job-1",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
                "kind": "pr_merged",
                "head_sha": "abc123",
                "failure_excerpt": None,
            },
        )
    ]


def test_ingress_ci_failure_emits_update_only() -> None:
    orch = Orchestrator(_settings(), _FakeSupervisor())
    orch.state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="Ship change",
        bundle_url="git@example.com/bundle.git",
        status="active",
    )
    add_job_to_state(
        orch.state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/workspace.git",
        goal="Ship change",
    )

    orch.process_events([
        {
            "id": "evt-cap",
            "type": "coordinator.capability.completed",
            "data": {
                "job_id": "job-1",
                "task_id": "task-1",
                "name": "git.pr_opened",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
            },
        },
        {
            "id": "evt-webhook",
            "type": EventTypes.INGRESS_GITHUB_RECEIVED,
            "data": {
                "kind": "ci_failed",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
                "failure_excerpt": "pytest failed",
            },
        },
    ])

    assert orch.drain_emissions() == [
        (
            EventTypes.ORCHESTRATOR_PR_UPDATED,
            {
                "job_id": "job-1",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
                "kind": "ci_failed",
                "head_sha": "",
                "failure_excerpt": "pytest failed",
            },
        ),
    ]
    assert [job for job in orch.state.jobs.values() if job.role == "resolver"] == []


def test_ingress_pr_merged_marks_task_completed_without_spawning_resolver() -> None:
    orch = Orchestrator(_settings(), _FakeSupervisor())
    orch.state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="Ship change",
        bundle_url="git@example.com/bundle.git",
        status="active",
    )
    add_job_to_state(
        orch.state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/workspace.git",
        goal="Ship change",
    )

    orch.process_events([
        {
            "id": "evt-cap",
            "type": "coordinator.capability.completed",
            "data": {
                "job_id": "job-1",
                "task_id": "task-1",
                "name": "git.pr_opened",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
            },
        },
        {
            "id": "evt-webhook",
            "type": EventTypes.INGRESS_GITHUB_RECEIVED,
            "data": {
                "kind": "pr_merged",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
                "head_sha": "abc123",
            },
        },
    ])

    assert orch.state.tasks["task-1"].status == "completed"
    assert [job for job in orch.state.jobs.values() if job.role == "resolver"] == []


def test_ingress_api_pr_url_matches_html_index() -> None:
    orch = Orchestrator(_settings(), _FakeSupervisor())
    orch.state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="Ship change",
        bundle_url="git@example.com/bundle.git",
        status="active",
    )
    add_job_to_state(
        orch.state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/workspace.git",
        goal="Ship change",
    )

    orch.process_events([
        {
            "id": "evt-cap",
            "type": "coordinator.capability.completed",
            "data": {
                "job_id": "job-1",
                "task_id": "task-1",
                "name": "git.pr_opened",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
            },
        },
        {
            "id": "evt-webhook",
            "type": EventTypes.INGRESS_GITHUB_RECEIVED,
            "data": {
                "kind": "ci_failed",
                "pr_url": "https://api.github.com/repos/acme/yoitsu/pulls/42",
                "failure_excerpt": "pytest failed",
            },
        },
    ])

    assert orch.drain_emissions() == [
        (
            EventTypes.ORCHESTRATOR_PR_UPDATED,
            {
                "job_id": "job-1",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
                "kind": "ci_failed",
                "head_sha": "",
                "failure_excerpt": "pytest failed",
            },
        )
    ]


def test_deserialize_rebuilds_pr_index_for_live_ingress_events() -> None:
    orch = Orchestrator(_settings(), _FakeSupervisor())
    orch.state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="Ship change",
        bundle_url="git@example.com/bundle.git",
        status="active",
    )
    job = add_job_to_state(
        orch.state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/workspace.git",
        goal="Ship change",
    )
    job.pr_url = "https://github.com/acme/yoitsu/pull/42"

    snapshot = orch.serialize_state()

    restored = Orchestrator(_settings(), _FakeSupervisor())
    restored.deserialize_state(snapshot)
    restored.process_events([
        {
            "id": "evt-webhook",
            "type": EventTypes.INGRESS_GITHUB_RECEIVED,
            "data": {
                "kind": "ci_failed",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
                "failure_excerpt": "pytest failed",
            },
        },
    ])

    assert restored.drain_emissions()[0][0] == EventTypes.ORCHESTRATOR_PR_UPDATED


def test_replay_of_historical_ingress_events_rebuilds_task_state_without_emissions() -> None:
    orch = Orchestrator(_settings(), _FakeSupervisor())
    orch.state.tasks["task-1"] = TaskState(
        task_id="task-1",
        goal="Ship change",
        bundle_url="git@example.com/bundle.git",
        status="active",
    )
    job = add_job_to_state(
        orch.state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        workspace_repo="git@example.com/workspace.git",
        goal="Ship change",
    )
    job.pr_url = "https://github.com/acme/yoitsu/pull/42"
    orch._rebuild_pr_url_index()

    orch.replay([
        {
            "id": "evt-webhook",
            "type": EventTypes.INGRESS_GITHUB_RECEIVED,
            "data": {
                "kind": "pr_merged",
                "pr_url": "https://github.com/acme/yoitsu/pull/42",
            },
        }
    ])

    assert orch.state.tasks["task-1"].status == "completed"
    assert orch.drain_emissions() == []
