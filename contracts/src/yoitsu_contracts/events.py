"""Event and Trace type definitions for yoitsu-v2.

Events: low-frequency lifecycle records, permanently retained.
Traces: high-frequency detail records, may be TTL'd.
"""

from __future__ import annotations

import datetime
from typing import ClassVar

from pydantic import BaseModel, Field


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


# ---------------------------------------------------------------------------
# Base types
# ---------------------------------------------------------------------------

class BaseEvent(BaseModel):
    """Base for all lifecycle events written to the events table."""

    event_type: ClassVar[str]
    job_id: str = ""
    ts: datetime.datetime = Field(default_factory=_utcnow)

    model_config = {"extra": "forbid"}


class BaseTrace(BaseModel):
    """Base for all trace records written to the traces table."""

    trace_type: ClassVar[str]
    job_id: str = ""
    ts: datetime.datetime = Field(default_factory=_utcnow)

    model_config = {"extra": "forbid"}


# ---------------------------------------------------------------------------
# Lifecycle Events  (→ events table)
# ---------------------------------------------------------------------------

class JobStartedEvent(BaseEvent):
    event_type: ClassVar[str] = "agent.job.started"
    bundle_path: str = ""
    role: str = ""
    goal: str = ""


class JobCompletedEvent(BaseEvent):
    event_type: ClassVar[str] = "agent.job.completed"
    summary: str = ""
    status: str = "complete"   # "complete" | "partial"
    git_ref: str = ""


class JobFailedEvent(BaseEvent):
    event_type: ClassVar[str] = "agent.job.failed"
    error: str
    traceback: str = ""
    code: str = ""


# ---------------------------------------------------------------------------
# Trace Records  (→ traces table)
# ---------------------------------------------------------------------------

class LLMRequestTrace(BaseTrace):
    trace_type: ClassVar[str] = "llm.request"
    model: str
    messages_count: int
    tools_count: int
    iteration: int


class LLMResponseTrace(BaseTrace):
    trace_type: ClassVar[str] = "llm.response"
    model: str
    finish_reason: str
    input_tokens: int
    output_tokens: int
    duration_ms: int


class ToolCalledTrace(BaseTrace):
    trace_type: ClassVar[str] = "tool.called"
    tool_name: str
    call_id: str
    arguments_preview: str = ""   # first 256 chars of JSON


class ToolResultTrace(BaseTrace):
    trace_type: ClassVar[str] = "tool.result"
    tool_name: str
    call_id: str
    success: bool
    duration_ms: int
    output_preview: str = ""      # first 512 chars


class StageTransitionTrace(BaseTrace):
    trace_type: ClassVar[str] = "stage.transition"
    from_stage: str
    to_stage: str


class SpawnRequestTrace(BaseTrace):
    trace_type: ClassVar[str] = "job.spawn_request"
    tasks_json: str = ""          # JSON-serialized list of spawn tasks


# ---------------------------------------------------------------------------
# Registry helpers
# ---------------------------------------------------------------------------

EVENT_TYPES: dict[str, type[BaseEvent]] = {
    cls.event_type: cls
    for cls in [JobStartedEvent, JobCompletedEvent, JobFailedEvent]
}

TRACE_TYPES: dict[str, type[BaseTrace]] = {
    cls.trace_type: cls
    for cls in [
        LLMRequestTrace, LLMResponseTrace,
        ToolCalledTrace, ToolResultTrace,
        StageTransitionTrace, SpawnRequestTrace,
    ]
}
