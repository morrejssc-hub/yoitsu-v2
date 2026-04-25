from __future__ import annotations

from trenni.state import EvolutionProjection, TaskState, TrenniState, add_job_to_state, apply


BASE = "a" * 40
CANDIDATE = "b" * 40
NEXT = "c" * 40
TREE = "d" * 40


def test_evolution_projection_covers_accepted_audited_and_rejected_candidates() -> None:
    projection = EvolutionProjection()
    for event in [
        {"type": "evolution.baseline.accepted", "data": {"bundle_sha": BASE, "decided_by": "holo"}},
        {
            "type": "evolution.candidate.produced",
            "data": {"child_sha": CANDIDATE, "producer_role": "implementer"},
        },
        {
            "type": "evolution.audit.compared",
            "data": {
                "baseline_sha": BASE,
                "candidate_sha": CANDIDATE,
                "audit_tree_sha": TREE,
                "case_id": "bootstrap-base",
                "audit_task_id": "audit-1",
                "audit_report_path": "docs/reports/audit.md",
                "outcome": "fail",
            },
        },
        {
            "type": "evolution.candidate.produced",
            "data": {"child_sha": NEXT, "producer_role": "implementer"},
        },
        {
            "type": "evolution.candidate.rejected",
            "data": {"candidate_sha": NEXT, "reason": "regressed", "decided_by": "holo"},
        },
    ]:
        projection.apply(event)

    state = projection.state()
    assert state.accepted_baseline_sha == BASE
    assert state.latest_candidate_sha == NEXT
    assert state.last_audit is not None
    assert state.last_audit.outcome == "fail"
    assert state.recommended_audit_candidate_sha is None
    assert state.unreviewed_head_sha is None


def test_audit_fail_without_rejection_is_audited_but_not_recommended() -> None:
    projection = EvolutionProjection()
    for event in [
        {
            "type": "evolution.candidate.produced",
            "data": {"child_sha": CANDIDATE, "producer_role": "implementer"},
        },
        {
            "type": "evolution.audit.compared",
            "data": {
                "baseline_sha": BASE,
                "candidate_sha": CANDIDATE,
                "audit_tree_sha": TREE,
                "case_id": "bootstrap-base",
                "audit_task_id": "audit-1",
                "audit_report_path": "docs/reports/audit.md",
                "outcome": "fail",
            },
        },
    ]:
        projection.apply(event)

    state = projection.state()
    assert state.last_audit is not None
    assert state.last_audit.candidate_sha == CANDIDATE
    assert state.last_audit.outcome == "fail"
    assert state.recommended_audit_candidate_sha is None
    assert state.unreviewed_head_sha is None


def test_audit_run_analyzer_result_does_not_increment_replay_observations() -> None:
    state = TrenniState()
    state.tasks["task-1"] = TaskState(task_id="task-1", goal="goal", bundle_url="repo")
    add_job_to_state(
        state,
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="repo",
        workspace_repo="repo",
        goal="goal",
    )

    apply(state, {"type": "coordinator.analyzer.result", "data": {"job_id": "job-1", "audit_run": True}})
    assert state.bundle_observations == {}

    apply(state, {"type": "coordinator.analyzer.result", "data": {"job_id": "job-1"}})
    assert state.bundle_observations == {"repo": 1}
