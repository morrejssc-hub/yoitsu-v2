"""Tests for the event taxonomy defined in event-taxonomy.md.

Verifies:
  - All new event constants exist with correct 3-part values
  - Old/deleted constants are removed
  - New payload models serialize correctly
  - No forbidden event patterns exist
"""

from __future__ import annotations

import pytest

from yoitsu_contracts import events as ev


# ===========================================================================
# §1  Three-part naming: every constant value must be exactly source.type.step
# ===========================================================================

class TestThreePartNaming:
    """All event type strings must follow the source.type.step convention."""

    def _all_values(self) -> list[str]:
        return [
            v for k, v in vars(ev.EventTypes).items()
            if isinstance(v, str) and "." in v and k.isupper()
        ]

    def test_all_events_have_exactly_three_parts(self):
        for v in self._all_values():
            parts = v.split(".")
            assert len(parts) == 3, f"Event {v!r} has {len(parts)} parts, expected 3"

    def test_no_underscore_in_step_segment(self):
        """Step segments should not contain multiple semantic cuts (e.g. coordinator_post_completion_crash)."""
        for v in self._all_values():
            parts = v.split(".")
            step = parts[2]
            # Single underscore is fine (e.g. post_completion), but no camelCase mashed words
            assert "_" not in step or step.count("_") <= 2, \
                f"Step {step!r} in {v!r} looks like it encodes too many concepts"


# ===========================================================================
# §2  New constants must exist
# ===========================================================================

class TestNewConstantsExist:
    """Every constant defined in event-taxonomy.md §5.1 must be present."""

    # Trenni ControlPlane lifecycle
    def test_trenni_control_plane_started(self):
        assert ev.EventTypes.TRENNI_CONTROL_PLANE_STARTED == "trenni.control_plane.started"

    def test_trenni_control_plane_inited(self):
        assert ev.EventTypes.TRENNI_CONTROL_PLANE_INITED == "trenni.control_plane.inited"

    def test_trenni_control_plane_paused(self):
        assert ev.EventTypes.TRENNI_CONTROL_PLANE_PAUSED == "trenni.control_plane.paused"

    def test_trenni_control_plane_resumed(self):
        assert ev.EventTypes.TRENNI_CONTROL_PLANE_RESUMED == "trenni.control_plane.resumed"

    def test_trenni_control_plane_terminated(self):
        assert ev.EventTypes.TRENNI_CONTROL_PLANE_TERMINATED == "trenni.control_plane.terminated"

    # Supervisor job lifecycle
    def test_supervisor_job_queued(self):
        assert ev.EventTypes.SUPERVISOR_JOB_QUEUED == "supervisor.job.queued"

    def test_supervisor_job_dequeued(self):
        assert ev.EventTypes.SUPERVISOR_JOB_DEQUEUED == "supervisor.job.dequeued"

    def test_supervisor_job_crashed(self):
        assert ev.EventTypes.SUPERVISOR_JOB_CRASHED == "supervisor.job.crashed"

    def test_supervisor_container_started(self):
        assert ev.EventTypes.SUPERVISOR_CONTAINER_STARTED == "supervisor.container.started"

    def test_supervisor_container_stopped(self):
        assert ev.EventTypes.SUPERVISOR_CONTAINER_STOPPED == "supervisor.container.stopped"

    # Coordinator stage events
    def test_coordinator_stage_entered(self):
        assert ev.EventTypes.COORDINATOR_STAGE_ENTERED == "coordinator.stage.entered"

    def test_coordinator_stage_completed(self):
        assert ev.EventTypes.COORDINATOR_STAGE_COMPLETED == "coordinator.stage.completed"

    def test_coordinator_stage_failed(self):
        assert ev.EventTypes.COORDINATOR_STAGE_FAILED == "coordinator.stage.failed"

    # Coordinator capability events
    def test_coordinator_capability_completed(self):
        assert ev.EventTypes.COORDINATOR_CAPABILITY_COMPLETED == "coordinator.capability.completed"

    def test_coordinator_capability_failed(self):
        assert ev.EventTypes.COORDINATOR_CAPABILITY_FAILED == "coordinator.capability.failed"

    # Coordinator analyzer events
    def test_coordinator_analyzer_result(self):
        assert ev.EventTypes.COORDINATOR_ANALYZER_RESULT == "coordinator.analyzer.result"

    def test_coordinator_analyzer_failed(self):
        assert ev.EventTypes.COORDINATOR_ANALYZER_FAILED == "coordinator.analyzer.failed"

    # Coordinator job terminal events
    def test_coordinator_job_completed(self):
        assert ev.EventTypes.COORDINATOR_JOB_COMPLETED == "coordinator.job.completed"

    def test_coordinator_job_failed(self):
        assert ev.EventTypes.COORDINATOR_JOB_FAILED == "coordinator.job.failed"

    # Agent spawn events (split)
    def test_agent_job_requested(self):
        assert ev.EventTypes.AGENT_JOB_REQUESTED == "agent.job.requested"

    # Evolution audit facts
    def test_evolution_events(self):
        assert ev.EventTypes.EVOLUTION_BASELINE_ACCEPTED == "evolution.baseline.accepted"
        assert ev.EventTypes.EVOLUTION_CANDIDATE_PRODUCED == "evolution.candidate.produced"
        assert ev.EventTypes.EVOLUTION_AUDIT_COMPARED == "evolution.audit.compared"
        assert ev.EventTypes.EVOLUTION_CANDIDATE_REJECTED == "evolution.candidate.rejected"

    def test_evolution_payload_validates_full_sha(self):
        with pytest.raises(ValueError, match="40-character"):
            ev.EvolutionCandidateRejectedData(
                candidate_sha="short",
                reason="regressed",
                decided_by="holo",
            )


# ===========================================================================
# §3  Retained constants must still exist
# ===========================================================================

class TestRetainedConstants:
    """Constants from the old schema that are kept unchanged."""

    def test_trigger_manual_received(self):
        assert ev.EventTypes.TRIGGER_MANUAL_RECEIVED == "trigger.manual.received"

    def test_trigger_external_received(self):
        assert ev.EventTypes.TRIGGER_EXTERNAL_RECEIVED == "trigger.external.received"

    def test_ingress_github_received(self):
        assert ev.EventTypes.INGRESS_GITHUB_RECEIVED == "ingress.github.received"

    def test_supervisor_job_launched(self):
        assert ev.EventTypes.SUPERVISOR_JOB_LAUNCHED == "supervisor.job.launched"

    def test_supervisor_job_failed(self):
        assert ev.EventTypes.SUPERVISOR_JOB_FAILED == "supervisor.job.failed"

    def test_orchestrator_task_created(self):
        assert ev.EventTypes.ORCHESTRATOR_TASK_CREATED == "orchestrator.task.created"

    def test_orchestrator_task_completed(self):
        assert ev.EventTypes.ORCHESTRATOR_TASK_COMPLETED == "orchestrator.task.completed"

    def test_orchestrator_task_failed(self):
        assert ev.EventTypes.ORCHESTRATOR_TASK_FAILED == "orchestrator.task.failed"

    def test_agent_job_started(self):
        assert ev.EventTypes.AGENT_JOB_STARTED == "agent.job.started"

    def test_agent_job_completed(self):
        assert ev.EventTypes.AGENT_JOB_COMPLETED == "agent.job.completed"

    def test_agent_job_failed(self):
        assert ev.EventTypes.AGENT_JOB_FAILED == "agent.job.failed"

    def test_agent_llm_request(self):
        assert ev.EventTypes.AGENT_LLM_REQUEST == "agent.llm.request"

    def test_agent_llm_response(self):
        assert ev.EventTypes.AGENT_LLM_RESPONSE == "agent.llm.response"

    def test_agent_tool_called(self):
        assert ev.EventTypes.AGENT_TOOL_CALLED == "agent.tool.called"

    def test_agent_tool_result(self):
        assert ev.EventTypes.AGENT_TOOL_RESULT == "agent.tool.result"


# ===========================================================================
# §4  Deleted constants must NOT exist
# ===========================================================================

class TestDeletedConstantsRemoved:
    """Old constants that must be removed per event-taxonomy.md §5.1."""

    def test_no_supervisor_coordinator_post_completion_crash(self):
        assert not hasattr(ev.EventTypes, "SUPERVISOR_COORDINATOR_POST_COMPLETION_CRASH")

    def test_no_runtime_job_completed(self):
        assert not hasattr(ev.EventTypes, "RUNTIME_JOB_COMPLETED")

    def test_no_runtime_job_failed(self):
        assert not hasattr(ev.EventTypes, "RUNTIME_JOB_FAILED")

    def test_no_agent_job_spawn_request(self):
        assert not hasattr(ev.EventTypes, "AGENT_JOB_SPAWN_REQUEST")

    def test_no_agent_stage_transition(self):
        assert not hasattr(ev.EventTypes, "AGENT_STAGE_TRANSITION")

    def test_no_observation_stage_timeout(self):
        assert not hasattr(ev.EventTypes, "OBSERVATION_STAGE_TIMEOUT")

    def test_no_observation_analyzer_failed(self):
        assert not hasattr(ev.EventTypes, "OBSERVATION_ANALYZER_FAILED")


# ===========================================================================
# §5  New payload models
# ===========================================================================

class TestCoordinatorStageData:
    def test_minimal(self):
        d = ev.CoordinatorStageData(job_id="j1", stage="prepare")
        assert d.job_id == "j1"
        assert d.stage == "prepare"
        assert d.duration_ms == 0
        assert d.error == ""

    def test_completed(self):
        d = ev.CoordinatorStageData(job_id="j1", stage="capabilities", duration_ms=500)
        payload = ev.event_data(d)
        assert payload["duration_ms"] == 500

    def test_failed(self):
        d = ev.CoordinatorStageData(job_id="j1", stage="finalize", error="boom")
        payload = ev.event_data(d)
        assert payload["error"] == "boom"


class TestCoordinatorCapabilityData:
    def test_minimal(self):
        d = ev.CoordinatorCapabilityData(job_id="j1", name="git", phase="setup")
        assert d.name == "git"
        assert d.phase == "setup"

    def test_with_details(self):
        d = ev.CoordinatorCapabilityData(
            job_id="j1", name="git", phase="finalize",
            details={"commit_sha": "abc123"},
        )
        payload = ev.event_data(d)
        assert payload["details"]["commit_sha"] == "abc123"

    def test_failed(self):
        d = ev.CoordinatorCapabilityData(
            job_id="j1", name="s3", phase="setup",
            error="bucket not found",
        )
        payload = ev.event_data(d)
        assert payload["error"] == "bucket not found"


class TestCoordinatorAnalyzerData:
    def test_result(self):
        d = ev.CoordinatorAnalyzerData(
            job_id="j1", name="complexity",
            duration_ms=100, output={"cyclomatic": 42},
        )
        payload = ev.event_data(d)
        assert payload["name"] == "complexity"
        assert payload["output"]["cyclomatic"] == 42

    def test_failed(self):
        d = ev.CoordinatorAnalyzerData(
            job_id="j1", name="coverage",
            error="timeout",
        )
        payload = ev.event_data(d)
        assert payload["error"] == "timeout"


class TestCoordinatorJobFailedData:
    def test_minimal(self):
        d = ev.CoordinatorJobFailedData(job_id="j1", stage="finalize", error="cap failed")
        payload = ev.event_data(d)
        assert payload["stage"] == "finalize"
        assert payload["error"] == "cap failed"

    def test_with_traceback(self):
        d = ev.CoordinatorJobFailedData(
            job_id="j1", stage="prepare",
            error="ImportError", traceback="Traceback...", code="E001",
        )
        payload = ev.event_data(d)
        assert payload["traceback"] == "Traceback..."
        assert payload["code"] == "E001"


class TestSupervisorJobQueuedData:
    def test_minimal(self):
        d = ev.SupervisorJobQueuedData(job_id="j1", task_id="t1", role="worker", queued_at=1_700_000_000.0)
        payload = ev.event_data(d)
        assert payload["role"] == "worker"
        assert payload["queued_at"] == 1_700_000_000.0


class TestSupervisorJobDequeuedData:
    def test_launching(self):
        d = ev.SupervisorJobDequeuedData(job_id="j1", reason="launching", wait_ms=250)
        payload = ev.event_data(d)
        assert payload["reason"] == "launching"
        assert payload["wait_ms"] == 250

    def test_conditions_lost(self):
        d = ev.SupervisorJobDequeuedData(
            job_id="j1", reason="conditions_lost",
            wait_ms=100, detail="task cancelled",
        )
        assert d.reason == "conditions_lost"

    def test_cancelled(self):
        d = ev.SupervisorJobDequeuedData(job_id="j1", reason="cancelled", wait_ms=50)
        assert d.reason == "cancelled"

    def test_requeue(self):
        d = ev.SupervisorJobDequeuedData(job_id="j1", reason="requeue", wait_ms=75)
        assert d.reason == "requeue"


class TestSupervisorJobCrashedData:
    def test_minimal(self):
        d = ev.SupervisorJobCrashedData(job_id="j1", pod_id="p1", exit_code=137)
        payload = ev.event_data(d)
        assert payload["exit_code"] == 137
        assert payload["phase"] == "post_success"


class TestAgentJobRequestedData:
    def test_single_job(self):
        d = ev.AgentJobRequestedData(
            job_id="j1",
            jobs=[ev.JobDescriptor(role="worker", sub_goal="implement")],
        )
        payload = ev.event_data(d)
        assert len(payload["jobs"]) == 1
        assert payload["jobs"][0]["role"] == "worker"

    def test_with_dependencies(self):
        d = ev.AgentJobRequestedData(
            job_id="j1",
            jobs=[
                ev.JobDescriptor(role="worker"),
                ev.JobDescriptor(role="worker"),
                ev.JobDescriptor(role="evaluator", after=["worker"]),
            ],
        )
        payload = ev.event_data(d)
        assert payload["jobs"][2]["after"] == ["worker"]

    def test_condition_default_immediate(self):
        d = ev.AgentJobRequestedData(
            job_id="j1",
            jobs=[ev.JobDescriptor(role="worker")],
        )
        assert d.jobs[0].condition == "immediate"

    def test_condition_all_terminal(self):
        d = ev.AgentJobRequestedData(
            job_id="j1",
            jobs=[ev.JobDescriptor(
                role="planner",
                after=["w1", "w2"],
                condition="all_terminal",
            )],
        )
        assert d.jobs[0].condition == "all_terminal"

    def test_condition_any_failed(self):
        d = ev.AgentJobRequestedData(
            job_id="j1",
            jobs=[ev.JobDescriptor(
                role="fallback",
                after=["primary"],
                condition="any_failed",
            )],
        )
        assert d.jobs[0].condition == "any_failed"

    def test_legacy_single_job_auto_wrap(self):
        """Old format without 'jobs' key but with 'role' should be auto-wrapped."""
        d = ev.AgentJobRequestedData.model_validate({
            "job_id": "j1",
            "role": "worker",
            "sub_goal": "do something",
        })
        assert len(d.jobs) == 1
        assert d.jobs[0].role == "worker"
        assert d.jobs[0].sub_goal == "do something"
        assert d.jobs[0].condition == "immediate"

    def test_legacy_format_with_after(self):
        """Legacy format with after should also be wrapped."""
        d = ev.AgentJobRequestedData.model_validate({
            "job_id": "j1",
            "role": "planner",
            "after": ["w1"],
        })
        assert len(d.jobs) == 1
        assert d.jobs[0].after == ["w1"]
        assert d.jobs[0].condition == "immediate"

    def test_legacy_format_preserves_condition(self):
        """Legacy format with condition should NOT be downgraded to immediate."""
        d = ev.AgentJobRequestedData.model_validate({
            "job_id": "j1",
            "role": "worker",
            "condition": "any_failed",
            "after": ["w1"],
        })
        assert len(d.jobs) == 1
        assert d.jobs[0].condition == "any_failed"
        assert d.jobs[0].after == ["w1"]


class TestJobDescriptorBackwardCompat:
    """JobRequest should remain importable as alias for JobDescriptor."""

    def test_job_request_is_alias(self):
        assert ev.JobRequest is ev.JobDescriptor

    def test_job_request_constructable(self):
        j = ev.JobRequest(role="worker", condition="all_terminal")
        assert j.role == "worker"
        assert j.condition == "all_terminal"



# ===========================================================================
# §6  Legacy model aliases must still exist
# ===========================================================================

class TestLegacyAliases:
    def test_job_started_event_exists(self):
        assert hasattr(ev, "JobStartedEvent")

    def test_job_completed_event_exists(self):
        assert hasattr(ev, "JobCompletedEvent")

    def test_job_failed_event_exists(self):
        assert hasattr(ev, "JobFailedEvent")


# ===========================================================================
# §7  SpawnTask and SpawnRequestData are replaced
# ===========================================================================

class TestSpawnModelsReplaced:
    """Old SpawnTask / SpawnRequestData should be removed; only JobDescriptor remains."""

    def test_no_spawn_request_data(self):
        assert not hasattr(ev, "SpawnRequestData")

    def test_no_spawn_task(self):
        assert not hasattr(ev, "SpawnTask")

    def test_no_agent_task_requested_contract(self):
        assert not hasattr(ev.EventTypes, "AGENT_TASK_REQUESTED")
        assert not hasattr(ev, "TaskRequest")
        assert not hasattr(ev, "AgentTaskRequestedData")

    def test_job_descriptor_exists(self):
        assert hasattr(ev, "JobDescriptor")

    def test_job_request_alias_exists(self):
        assert hasattr(ev, "JobRequest")

    def test_agent_job_requested_data_exists(self):
        assert hasattr(ev, "AgentJobRequestedData")


# ===========================================================================
# §8  Task lifecycle helper functions (§2.6)
# ===========================================================================

class TestTaskLifecycleHelpers:
    """Helper functions for task pending/completed/failed events per §2.6."""

    def test_task_pending_creates_correct_payload(self):
        payload = ev.task_pending(task_id="t1", exit_job_id="j1", reason="exit_failed")
        assert payload["task_id"] == "t1"
        assert payload["exit_job_id"] == "j1"
        assert payload["reason"] == "exit_failed"

    def test_task_pending_default_reason(self):
        payload = ev.task_pending(task_id="t1", exit_job_id="j1")
        assert payload["reason"] == "exit_failed"

    def test_task_pending_exit_result_invalid(self):
        payload = ev.task_pending(task_id="t1", exit_job_id="j1", reason="exit_result_invalid")
        assert payload["reason"] == "exit_result_invalid"

    def test_task_completed_creates_correct_payload(self):
        payload = ev.task_completed(task_id="t1", goal="g", bundle="b", exit_job_id="j1")
        assert payload["task_id"] == "t1"
        assert payload["goal"] == "g"
        assert payload["bundle"] == "b"
        assert payload["exit_job_id"] == "j1"

    def test_task_completed_optional_fields(self):
        payload = ev.task_completed(task_id="t1")
        assert payload["task_id"] == "t1"
        assert payload["goal"] == ""  # default empty string
        assert payload["bundle"] == ""  # default empty string

    def test_task_failed_creates_correct_payload(self):
        payload = ev.task_failed(task_id="t1", goal="g", bundle="b", exit_job_id="j1")
        assert payload["task_id"] == "t1"
        assert payload["goal"] == "g"
        assert payload["bundle"] == "b"
        assert payload["exit_job_id"] == "j1"

    def test_task_failed_optional_fields(self):
        payload = ev.task_failed(task_id="t1")
        assert payload["task_id"] == "t1"
        assert payload["goal"] == ""  # default empty string
        assert payload["bundle"] == ""  # default empty string

    def test_task_pending_data_model_exists(self):
        assert hasattr(ev, "TaskPendingData")

    def test_orchestrator_task_pending_constant_exists(self):
        assert hasattr(ev.EventTypes, "ORCHESTRATOR_TASK_PENDING")
        assert ev.EventTypes.ORCHESTRATOR_TASK_PENDING == "orchestrator.task.pending"

    def test_orchestrator_pr_updated_constant_exists(self):
        assert hasattr(ev.EventTypes, "ORCHESTRATOR_PR_UPDATED")
        assert ev.EventTypes.ORCHESTRATOR_PR_UPDATED == "orchestrator.pr.updated"

    def test_ingress_github_received_data_model_validates(self):
        payload = ev.IngressGithubReceivedData(
            kind="ci_failed",
            pr_url="https://github.com/acme/yoitsu/pull/42",
            head_sha="abc123",
            failure_excerpt="tests failed",
            delivery_id="delivery-1",
            github_event="check_suite",
        ).model_dump()

        assert payload["kind"] == "ci_failed"
        assert payload["pr_url"].endswith("/42")
        assert payload["failure_excerpt"] == "tests failed"

    def test_orchestrator_pr_updated_data_model_validates(self):
        payload = ev.OrchestratorPrUpdatedData(
            job_id="job-1",
            pr_url="https://github.com/acme/yoitsu/pull/42",
            kind="pr_conflict",
            head_sha="deadbeef",
        ).model_dump()

        assert payload == {
            "job_id": "job-1",
            "pr_url": "https://github.com/acme/yoitsu/pull/42",
            "kind": "pr_conflict",
            "head_sha": "deadbeef",
            "failure_excerpt": None,
        }

    def test_pr_update_kind_rejects_unknown_values(self):
        with pytest.raises(Exception):
            ev.OrchestratorPrUpdatedData(
                job_id="job-1",
                pr_url="https://github.com/acme/yoitsu/pull/42",
                kind="unexpected",
            )
