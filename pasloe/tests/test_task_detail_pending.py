"""Tests for TaskDetail handling of pending events and exit_job_id column.

Note: These tests import the TaskDetail class directly to avoid database
connection initialization during import. The database module is not needed
for testing the from_event and to_payload methods."""
import sys

# Mock pasloe.database before importing pasloe.domains.tasks
# This prevents the database engine creation during import
class _MockDatabase:
    def get_session(self):
        pass

sys.modules['pasloe.database'] = type(sys)('pasloe.database')
sys.modules['pasloe.database'].get_session = lambda: None

# Now we can safely import TaskDetail
from pasloe.domains.tasks import TaskDetail


class TestTaskDetailPendingEvent:
    """TaskDetail must correctly handle orchestrator.task.pending events."""

    def test_from_event_pending_extracts_exit_job_id(self) -> None:
        """orchestrator.task.pending event must extract exit_job_id."""
        detail = TaskDetail.from_event(
            event_id="e1",
            event_type="orchestrator.task.pending",
            data={
                "task_id": "t1",
                "exit_job_id": "j-eval",
                "reason": "exit_failed",
            },
        )
        assert detail.task_id == "t1"
        assert detail.state == "pending"
        assert detail.exit_job_id == "j-eval"
        assert detail.reason == "exit_failed"

    def test_from_event_pending_with_exit_result_invalid(self) -> None:
        """pending event with exit_result_invalid reason."""
        detail = TaskDetail.from_event(
            event_id="e2",
            event_type="orchestrator.task.pending",
            data={
                "task_id": "t2",
                "exit_job_id": "j-eval2",
                "reason": "exit_result_invalid",
            },
        )
        assert detail.reason == "exit_result_invalid"

    def test_from_event_completed_extracts_exit_job_id(self) -> None:
        """orchestrator.task.completed event must extract exit_job_id."""
        detail = TaskDetail.from_event(
            event_id="e3",
            event_type="orchestrator.task.completed",
            data={
                "task_id": "t1",
                "goal": "g",
                "bundle": "b",
                "exit_job_id": "j-eval",
            },
        )
        assert detail.task_id == "t1"
        assert detail.state == "completed"
        assert detail.exit_job_id == "j-eval"
        assert detail.goal == "g"
        assert detail.bundle == "b"

    def test_from_event_failed_extracts_exit_job_id(self) -> None:
        """orchestrator.task.failed event must extract exit_job_id."""
        detail = TaskDetail.from_event(
            event_id="e4",
            event_type="orchestrator.task.failed",
            data={
                "task_id": "t1",
                "goal": "g",
                "bundle": "b",
                "exit_job_id": "j-eval",
                "summary": "task failed",
            },
        )
        assert detail.task_id == "t1"
        assert detail.state == "failed"
        assert detail.exit_job_id == "j-eval"
        assert detail.summary == "task failed"

    def test_to_payload_includes_exit_job_id(self) -> None:
        """to_payload must include exit_job_id when present."""
        detail = TaskDetail.from_event(
            event_id="e5",
            event_type="orchestrator.task.pending",
            data={
                "task_id": "t1",
                "exit_job_id": "j-eval",
                "reason": "exit_failed",
            },
        )
        payload = detail.to_payload()
        assert "exit_job_id" in payload
        assert payload["exit_job_id"] == "j-eval"
        assert "reason" in payload
        assert payload["reason"] == "exit_failed"

    def test_to_payload_skips_none_exit_job_id(self) -> None:
        """to_payload must not include null exit_job_id."""
        detail = TaskDetail.from_event(
            event_id="e6",
            event_type="orchestrator.task.created",
            data={
                "task_id": "t1",
                "goal": "g",
                "bundle": "b",
                # no exit_job_id
            },
        )
        payload = detail.to_payload()
        assert "exit_job_id" not in payload
        assert "reason" not in payload

    def test_from_event_created_has_no_exit_job_id(self) -> None:
        """orchestrator.task.created event typically has no exit_job_id."""
        detail = TaskDetail.from_event(
            event_id="e7",
            event_type="orchestrator.task.created",
            data={
                "task_id": "t1",
                "goal": "g",
                "bundle": "b",
                "default_exit_role": "evaluator",
            },
        )
        assert detail.task_id == "t1"
        assert detail.state == "created"
        assert detail.exit_job_id is None
        assert detail.default_exit_role == "evaluator"
        assert detail.reason is None

    def test_to_payload_includes_default_exit_role(self) -> None:
        """created events preserve the default exit role for task queries."""
        detail = TaskDetail.from_event(
            event_id="e8",
            event_type="orchestrator.task.created",
            data={
                "task_id": "t1",
                "goal": "g",
                "bundle": "b",
                "default_exit_role": "verifier",
            },
        )
        payload = detail.to_payload()
        assert payload["default_exit_role"] == "verifier"


class TestTaskDetailFieldsExist:
    """Verify TaskDetail has the required fields."""

    def test_exit_job_id_field_exists(self) -> None:
        """TaskDetail must have exit_job_id column."""
        # Check that the mapped_column exists by accessing the attribute
        detail = TaskDetail(
            event_id="test",
            task_id="t1",
            state="pending",
        )
        assert hasattr(detail, "exit_job_id")
        assert detail.exit_job_id is None  # default null

    def test_reason_field_exists(self) -> None:
        """TaskDetail must have reason column for pending events."""
        detail = TaskDetail(
            event_id="test",
            task_id="t1",
            state="pending",
        )
        assert hasattr(detail, "reason")
        assert detail.reason is None  # default null

    def test_default_exit_role_field_exists(self) -> None:
        """TaskDetail must store the default_exit_role from task.created."""
        detail = TaskDetail(
            event_id="test",
            task_id="t1",
            state="created",
        )
        assert hasattr(detail, "default_exit_role")
        assert detail.default_exit_role is None
