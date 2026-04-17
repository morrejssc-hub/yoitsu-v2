"""Event type constants and typed payloads for yoitsu-v2.

All events follow the <layer>.<domain>.<state> naming convention and are
stored in Pasloe's events table with domain-specific detail_* tables.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Event type string constants
# ---------------------------------------------------------------------------

class EventTypes:
    # Trigger layer
    TRIGGER_MANUAL_RECEIVED = "trigger.manual.received"
    TRIGGER_EXTERNAL_RECEIVED = "trigger.external.received"

    # Supervisor layer (Trenni, Pod lifecycle)
    SUPERVISOR_JOB_LAUNCHED = "supervisor.job.launched"
    SUPERVISOR_JOB_FAILED = "supervisor.job.failed"
    SUPERVISOR_COORDINATOR_POST_COMPLETION_CRASH = "supervisor.coordinator_post_completion_crash"

    # Agent layer (Runner/Agent container)
    AGENT_JOB_STARTED = "agent.job.started"
    AGENT_JOB_COMPLETED = "agent.job.completed"
    AGENT_JOB_FAILED = "agent.job.failed"
    AGENT_JOB_SPAWN_REQUEST = "agent.job.spawn_request"
    AGENT_LLM_REQUEST = "agent.llm.request"
    AGENT_LLM_RESPONSE = "agent.llm.response"
    AGENT_TOOL_CALLED = "agent.tool.called"
    AGENT_TOOL_RESULT = "agent.tool.result"
    AGENT_STAGE_TRANSITION = "agent.stage.transition"

    # Runtime layer (Coordinator, after finalization)
    RUNTIME_JOB_COMPLETED = "runtime.job.completed"
    RUNTIME_JOB_FAILED = "runtime.job.failed"

    # Orchestrator layer (Trenni, Task lifecycle)
    ORCHESTRATOR_TASK_CREATED = "orchestrator.task.created"
    ORCHESTRATOR_TASK_COMPLETED = "orchestrator.task.completed"
    ORCHESTRATOR_TASK_FAILED = "orchestrator.task.failed"

    # Observation layer (Coordinator post-success phase)
    # Format: observation.<analyzer_name> for results (Trenni counts startswith("observation."))
    # Diagnostics follow the same prefix so they're excluded by _OBSERVATION_DIAGNOSTICS.
    OBSERVATION_ANALYZER_FAILED = "observation.analyzer_failed"
    OBSERVATION_STAGE_TIMEOUT = "observation.stage_timeout"


# ---------------------------------------------------------------------------
# Typed event data payloads (used to construct validated dicts for append_event)
# ---------------------------------------------------------------------------

class TriggerManualData(BaseModel):
    goal: str
    bundle_url: str
    role: str = "worker"
    task_id: str = ""

    model_config = {"extra": "allow"}


class JobLaunchedData(BaseModel):
    job_id: str
    task_id: str
    role: str
    bundle_url: str
    pod_id: str = ""

    model_config = {"extra": "allow"}


class JobStartedData(BaseModel):
    job_id: str
    bundle_path: str = ""
    bundle_sha: str = ""
    role: str = ""
    goal: str = ""
    workspace: str = ""

    model_config = {"extra": "allow"}


class JobCompletedData(BaseModel):
    job_id: str
    task_id: str = ""
    bundle_sha: str = ""
    summary: str = ""
    git_ref: str = ""
    published_refs: list[dict[str, str]] = []

    model_config = {"extra": "allow"}


class JobFailedData(BaseModel):
    job_id: str
    task_id: str = ""
    bundle_sha: str = ""
    error: str = ""
    traceback: str = ""
    code: str = ""

    model_config = {"extra": "allow"}


class SpawnTask(BaseModel):
    goal: str
    role: str
    bundle_url: str = ""
    task_id: str = ""

    model_config = {"extra": "allow"}


class SpawnRequestData(BaseModel):
    job_id: str
    tasks: list[SpawnTask]

    model_config = {"extra": "allow"}


class TaskCreatedData(BaseModel):
    task_id: str
    goal: str
    bundle: str = ""
    trigger: str = ""

    model_config = {"extra": "allow"}


# ---------------------------------------------------------------------------
# Legacy compatibility — keep old class names to avoid breaking existing runner code
# ---------------------------------------------------------------------------

class _LegacyEvent(BaseModel):
    job_id: str = ""
    model_config = {"extra": "allow"}


JobStartedEvent = _LegacyEvent
JobCompletedEvent = _LegacyEvent
JobFailedEvent = _LegacyEvent


def event_data(model: BaseModel) -> dict[str, Any]:
    """Convert a typed payload model to a plain dict for append_event(data=...)."""
    return model.model_dump(exclude_none=False)
