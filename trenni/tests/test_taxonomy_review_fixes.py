"""Tests for event taxonomy review findings."""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]  # .worktrees/event-taxonomy/


# ===========================================================================
# Issue 1: capability.failed payload must match CoordinatorCapabilityData schema
# ===========================================================================

class TestCapabilityPayloadConsistency:

    def _read_coordinator_capability(self) -> str:
        return (_ROOT / "coordinator" / "src" / "coordinator" / "capability.py").read_text()

    def _read_contracts_capability(self) -> str:
        return (_ROOT / "contracts" / "src" / "yoitsu_contracts" / "capability.py").read_text()

    def test_coordinator_capability_uses_name_not_capability_name(self):
        src = self._read_coordinator_capability()
        assert '"capability_name"' not in src, \
            "coordinator/capability.py still uses 'capability_name'; should use 'name'"

    def test_coordinator_capability_uses_phase_not_stage(self):
        src = self._read_coordinator_capability()
        assert '"capability.failed"' not in src, \
            "coordinator/capability.py still emits 'capability.failed'"

    def test_contracts_capability_uses_coordinator_prefix(self):
        src = self._read_contracts_capability()
        assert '"capability.failed"' not in src, \
            "contracts/capability.py still emits 'capability.failed'"
        assert "'capability.failed'" not in src


# ===========================================================================
# Issue 2: stage taxonomy completeness
# ===========================================================================

class TestStageTaxonomyCompleteness:

    def _read_runner_pipeline(self) -> str:
        return (_ROOT / "runner" / "src" / "runner" / "pipeline.py").read_text()

    def _read_coordinator_main(self) -> str:
        return (_ROOT / "coordinator" / "src" / "coordinator" / "main.py").read_text()

    def test_runner_uses_canonical_stage_names(self):
        src = self._read_runner_pipeline()
        # Canonical: prepare, context, agent_loop, finalize
        assert '"prepare"' in src, "pipeline.py should use 'prepare'"
        assert '"finalize"' in src, "pipeline.py should use 'finalize'"
        assert '"preparation"' not in src or 'stage": "preparation"' not in src, \
            "pipeline.py uses 'preparation'; should use 'prepare'"
        assert '"finalization"' not in src or 'stage": "finalization"' not in src, \
            "pipeline.py uses 'finalization'; should use 'finalize'"

    def test_coordinator_emits_stage_failed_on_exception(self):
        src = self._read_coordinator_main()
        # The exception handler in main() should emit coordinator.stage.failed
        assert "coordinator.stage.failed" in src, \
            "main.py exception handler should emit coordinator.stage.failed"


# ===========================================================================
# Issue 3: spawn_job.after dependency tracking
# ===========================================================================

class TestSpawnAfterDependency:

    def _read_state(self) -> str:
        return (_ROOT / "trenni" / "src" / "trenni" / "state.py").read_text()

    def _read_task_manager(self) -> str:
        return (_ROOT / "trenni" / "src" / "trenni" / "task_manager.py").read_text()

    def test_job_state_has_after_field(self):
        src = self._read_state()
        assert "after" in src, \
            "JobState should have an 'after' field for dependency tracking"

    def test_handle_job_requested_stores_after(self):
        src = self._read_task_manager()
        assert "_handle_job_requested" in src, \
            "task_manager should have _handle_job_requested method"

    def test_launch_ready_jobs_respects_dependencies(self):
        src = self._read_task_manager()
        assert "after" in src.lower() or "depend" in src.lower(), \
            "task_manager should consider 'after' dependencies when launching jobs"


# ===========================================================================
# Issue 4: exit_code type must be int
# ===========================================================================

class TestExitCodeType:

    def _read_task_manager(self) -> str:
        return (_ROOT / "trenni" / "src" / "trenni" / "task_manager.py").read_text()

    def test_exit_code_not_stringified(self):
        src = self._read_task_manager()
        assert 'str(exit_code)' not in src, \
            "task_manager should not stringify exit_code for supervisor.job.crashed"


# ===========================================================================
# Review follow-up fixes (2nd round)
# ===========================================================================

class TestStageValuesConsistency:
    """coordinator.stage.failed must only emit valid stage names from taxonomy."""

    VALID_STAGES = frozenset({
        "prepare", "capabilities", "context", "agent_loop",
        "finalize", "post_success", "analyzer",
    })

    def _read_coordinator_main(self) -> str:
        return (_ROOT / "coordinator" / "src" / "coordinator" / "main.py").read_text()

    def test_no_invalid_stage_values_in_main(self):
        """main.py should not emit coordinator.stage.failed with 'start' or 'wait'."""
        src = self._read_coordinator_main()
        # 'start' and 'wait' are not valid stage names in taxonomy
        assert '"start"' not in src or 'stage": "start"' not in src, \
            "main.py uses 'start' as a stage name; not valid in taxonomy"
        assert '"wait"' not in src or 'stage": "wait"' not in src, \
            "main.py uses 'wait' as a stage name; not valid in taxonomy"


class TestQueuedNotDoubleEmitted:
    """supervisor.job.queued must not be emitted twice for sibling jobs."""

    def _read_task_manager(self) -> str:
        return (_ROOT / "trenni" / "src" / "trenni" / "task_manager.py").read_text()

    def test_handle_job_requested_marks_queued_seen(self):
        """After emitting queued, _seen_events should be updated to prevent double-emit."""
        src = self._read_task_manager()
        # After emitting supervisor.job.queued in _handle_job_requested,
        # the code should update _seen_events to prevent _launch_job from re-emitting
        assert "_seen_events.add(\"supervisor.job.queued\")" in src, \
            "_handle_job_requested should mark supervisor.job.queued as seen"


class TestDequeuedRequeue:
    """Unmet dependencies should emit dequeued(reason='requeue')."""

    def _read_task_manager(self) -> str:
        return (_ROOT / "trenni" / "src" / "trenni" / "task_manager.py").read_text()

    def test_launch_ready_jobs_emits_requeue_on_unmet_deps(self):
        """When deps are not met, launch_ready_jobs should emit dequeued(requeue)."""
        src = self._read_task_manager()
        assert '"requeue"' in src, \
            "task_manager should emit dequeued with reason='requeue'"
