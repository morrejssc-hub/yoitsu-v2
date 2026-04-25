"""Event type constants and typed payloads for yoitsu-v2.

All events follow the <source>.<type>.<step> three-part naming convention
and are stored in Pasloe's events table with domain-specific detail_* tables.

Per event-taxonomy.md §5.1:
  - `runtime.job.*` → `coordinator.job.*`
  - `observation.*` → `coordinator.analyzer.*` + `coordinator.stage.*`
  - `capability.*` → `coordinator.capability.*`
  - `agent.stage.*` → `coordinator.stage.*` (Scheme A: logical归属)
  - `agent.job.spawn_request` → `agent.job.requested`
  - `supervisor.coordinator_post_completion_crash` → `supervisor.job.crashed`
  - New: `trenni.control_plane.*`, `supervisor.job.queued/dequeued`
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, model_validator


# ---------------------------------------------------------------------------
# Artifact reference types (per artifact-reference-model.md)
# ---------------------------------------------------------------------------

class GitRef(BaseModel):
    """Immutable reference to code / text / diffable content in a git repo."""
    repo: str          # Git URL (HTTPS / SSH)
    sha: str           # Full 40-char commit sha
    path: Optional[str] = None   # Repo-relative path
    ref_hint: Optional[str] = None  # Human-readable branch/tag (non-authoritative)

    model_config = {"extra": "ignore"}


class BlobRef(BaseModel):
    """Immutable reference to binary / non-repo artifact."""
    uri: str            # Stable URI (s3://, file://, https)
    digest: str         # Content digest, e.g. "sha256:ab12..."
    size: int           # Byte count
    mime: Optional[str] = None
    storage_version: Optional[str] = None

    model_config = {"extra": "ignore"}


# ---------------------------------------------------------------------------
# Task environment fingerprint (per task-environment-fingerprint proposal)
# ---------------------------------------------------------------------------

class TaskEnvBudget(BaseModel):
    """Resource budget for a Factorio task run."""
    wall_seconds: Optional[int] = None
    ticks: Optional[int] = None

    model_config = {"extra": "ignore"}


class TaskEnvRef(BaseModel):
    """Environment fingerprint for a Factorio task.

    Captures save file, mods, Factorio version, scenario, map seed,
    acceptance test reference, and budget. All *_ref fields follow the
    artifact reference model (blob_ref or git_ref).
    """
    save_ref: Optional[BlobRef] = None
    mods_ref: Optional[BlobRef | GitRef] = None
    factorio_version: Optional[str] = None
    scenario: Optional[str] = None
    map_seed: Optional[str] = None
    acceptance_ref: Optional[GitRef] = None
    budget: Optional[TaskEnvBudget] = None

    model_config = {"extra": "ignore"}


# ---------------------------------------------------------------------------
# Event type string constants
# ---------------------------------------------------------------------------

class EventTypes:
    # Trigger layer
    TRIGGER_MANUAL_RECEIVED = "trigger.manual.received"
    TRIGGER_EXTERNAL_RECEIVED = "trigger.external.received"

    # Ingress layer
    INGRESS_GITHUB_RECEIVED = "ingress.github.received"

    # Bundle / trigger rejection (fail-fast validation)
    TRENNI_BUNDLE_REJECTED = "trenni.bundle.rejected"
    TRIGGER_REJECTED = "trigger.validation.rejected"

    # Trenni ControlPlane lifecycle
    TRENNI_CONTROL_PLANE_STARTED = "trenni.control_plane.started"
    TRENNI_CONTROL_PLANE_INITED = "trenni.control_plane.inited"
    TRENNI_CONTROL_PLANE_PAUSED = "trenni.control_plane.paused"
    TRENNI_CONTROL_PLANE_RESUMED = "trenni.control_plane.resumed"
    TRENNI_CONTROL_PLANE_TERMINATED = "trenni.control_plane.terminated"

    # Orchestrator layer (Trenni, Task lifecycle)
    ORCHESTRATOR_TASK_CREATED = "orchestrator.task.created"
    ORCHESTRATOR_TASK_COMPLETED = "orchestrator.task.completed"
    ORCHESTRATOR_TASK_FAILED = "orchestrator.task.failed"
    ORCHESTRATOR_TASK_PENDING = "orchestrator.task.pending"  # Per §2.6: exit job failed
    ORCHESTRATOR_PR_UPDATED = "orchestrator.pr.updated"

    # Supervisor layer (Trenni, Pod lifecycle)
    SUPERVISOR_JOB_QUEUED = "supervisor.job.queued"
    SUPERVISOR_JOB_DEQUEUED = "supervisor.job.dequeued"
    SUPERVISOR_JOB_LAUNCHED = "supervisor.job.launched"
    SUPERVISOR_JOB_FAILED = "supervisor.job.failed"
    SUPERVISOR_JOB_CRASHED = "supervisor.job.crashed"
    SUPERVISOR_CONTAINER_STARTED = "supervisor.container.started"
    SUPERVISOR_CONTAINER_STOPPED = "supervisor.container.stopped"

    # Coordinator: stage events
    COORDINATOR_STAGE_ENTERED = "coordinator.stage.entered"
    COORDINATOR_STAGE_COMPLETED = "coordinator.stage.completed"
    COORDINATOR_STAGE_FAILED = "coordinator.stage.failed"

    # Coordinator: capability events
    COORDINATOR_CAPABILITY_COMPLETED = "coordinator.capability.completed"
    COORDINATOR_CAPABILITY_FAILED = "coordinator.capability.failed"

    # Coordinator: analyzer events
    COORDINATOR_ANALYZER_RESULT = "coordinator.analyzer.result"
    COORDINATOR_ANALYZER_FAILED = "coordinator.analyzer.failed"

    # Coordinator: job terminal events (replaces runtime.job.*)
    COORDINATOR_JOB_COMPLETED = "coordinator.job.completed"
    COORDINATOR_JOB_FAILED = "coordinator.job.failed"

    # Trenni checkpoint events
    TRENNI_CHECKPOINT_WRITTEN = "trenni.checkpoint.written"
    TRENNI_CHECKPOINT_FAILED = "trenni.checkpoint.failed"

    # Orchestrator stall recovery
    ORCHESTRATOR_TASK_STALL_RECOVERED = "orchestrator.task.stall_recovered"

    # Agent layer (Runner/Agent container)
    AGENT_JOB_STARTED = "agent.job.started"
    AGENT_JOB_COMPLETED = "agent.job.completed"
    AGENT_JOB_FAILED = "agent.job.failed"
    AGENT_JOB_REQUESTED = "agent.job.requested"        # replaces spawn_request
    AGENT_LLM_REQUEST = "agent.llm.request"
    AGENT_LLM_RESPONSE = "agent.llm.response"
    AGENT_TOOL_CALLED = "agent.tool.called"
    AGENT_TOOL_RESULT = "agent.tool.result"

    # Evolution audit facts
    EVOLUTION_BASELINE_ACCEPTED = "evolution.baseline.accepted"
    EVOLUTION_CANDIDATE_PRODUCED = "evolution.candidate.produced"
    EVOLUTION_AUDIT_COMPARED = "evolution.audit.compared"
    EVOLUTION_CANDIDATE_REJECTED = "evolution.candidate.rejected"


# ---------------------------------------------------------------------------
# Typed event data payloads
# ---------------------------------------------------------------------------

class TriggerManualData(BaseModel):
    goal: str
    bundle_url: str
    bundle_ref: str = ""
    role: str = "worker"
    task_id: str = ""

    model_config = {"extra": "allow"}


PrUpdateKind = Literal["pr_merged", "pr_abandoned", "ci_failed", "pr_conflict"]


class IngressGithubReceivedData(BaseModel):
    kind: PrUpdateKind
    pr_url: str
    head_sha: str = ""
    failure_excerpt: str | None = None
    delivery_id: str = ""
    github_event: str = ""

    model_config = {"extra": "allow"}


class OrchestratorPrUpdatedData(BaseModel):
    job_id: str
    pr_url: str
    kind: PrUpdateKind
    head_sha: str = ""
    failure_excerpt: str | None = None

    model_config = {"extra": "allow"}


class JobLaunchedData(BaseModel):
    job_id: str
    task_id: str
    role: str
    bundle_url: str
    bundle_ref: str = ""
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


class TaskCreatedData(BaseModel):
    task_id: str
    goal: str
    bundle: str = ""
    bundle_ref: str = ""
    trigger: str = ""
    default_exit_role: str = "evaluator"
    task_env_ref: Optional[dict[str, Any]] = None  # TaskEnvRef as raw dict

    model_config = {"extra": "allow"}


# --- Trenni ControlPlane lifecycle payloads (§3.2) ---

class TrenniControlPlaneData(BaseModel):
    reason: str = ""          # e.g. "startup", "sigterm", "manual_pause"
    tasks_known: int = 0      # number of tasks in state at time of event
    jobs_known: int = 0       # number of jobs in state at time of event

    model_config = {"extra": "allow"}


# --- Coordinator stage payloads ---

class CoordinatorStageData(BaseModel):
    job_id: str
    stage: str                # prepare | capabilities | context | agent_loop | finalize | post_success
    duration_ms: int = 0      # completed/failed 填
    error: str = ""           # failed 填

    model_config = {"extra": "allow"}


# --- Coordinator capability payloads ---

class CoordinatorCapabilityData(BaseModel):
    job_id: str
    name: str                 # "git", "s3", "observation", ...
    phase: str                # "setup" | "finalize"
    details: dict = {}        # capability-specific extras
    error: str = ""           # failed 填

    model_config = {"extra": "allow"}


# --- Coordinator analyzer payloads ---

class CoordinatorAnalyzerData(BaseModel):
    job_id: str
    name: str                 # analyzer name
    duration_ms: int = 0
    output: dict = {}         # result 用
    error: str = ""           # failed 用
    audit_run: bool = False

    model_config = {"extra": "allow"}


def _validate_sha(value: str, field_name: str) -> str:
    if len(value) != 40 or any(ch not in "0123456789abcdefABCDEF" for ch in value):
        raise ValueError(f"{field_name} must be a 40-character git sha")
    return value.lower()


class EvolutionBaselineAcceptedData(BaseModel):
    bundle_sha: str
    prior_baseline_sha: str | None = None
    audit_report_path: str | None = None
    decided_by: str

    model_config = {"extra": "allow"}

    @model_validator(mode="after")
    def validate_shas(self) -> "EvolutionBaselineAcceptedData":
        self.bundle_sha = _validate_sha(self.bundle_sha, "bundle_sha")
        if self.prior_baseline_sha:
            self.prior_baseline_sha = _validate_sha(self.prior_baseline_sha, "prior_baseline_sha")
        return self


class EvolutionCandidateProducedData(BaseModel):
    parent_sha: str | None = None
    child_sha: str
    producer_role: str = ""
    producer_job_id: str = ""
    pr_url: str | None = None
    merge_method: str | None = None

    model_config = {"extra": "allow"}

    @model_validator(mode="after")
    def validate_shas(self) -> "EvolutionCandidateProducedData":
        if self.parent_sha:
            self.parent_sha = _validate_sha(self.parent_sha, "parent_sha")
        self.child_sha = _validate_sha(self.child_sha, "child_sha")
        return self


EvolutionAuditOutcome = Literal["pass", "fail", "infra_invalid"]


class EvolutionAuditComparedData(BaseModel):
    baseline_sha: str
    candidate_sha: str
    audit_tree_sha: str
    case_id: str
    audit_task_id: str
    audit_report_path: str
    outcome: EvolutionAuditOutcome

    model_config = {"extra": "allow"}

    @model_validator(mode="after")
    def validate_shas(self) -> "EvolutionAuditComparedData":
        self.baseline_sha = _validate_sha(self.baseline_sha, "baseline_sha")
        self.candidate_sha = _validate_sha(self.candidate_sha, "candidate_sha")
        self.audit_tree_sha = _validate_sha(self.audit_tree_sha, "audit_tree_sha")
        return self


class EvolutionCandidateRejectedData(BaseModel):
    candidate_sha: str
    reason: str
    decided_by: str
    audit_task_id: str | None = None

    model_config = {"extra": "allow"}

    @model_validator(mode="after")
    def validate_shas(self) -> "EvolutionCandidateRejectedData":
        self.candidate_sha = _validate_sha(self.candidate_sha, "candidate_sha")
        return self


# --- Coordinator job failed payload ---

class CoordinatorJobFailedData(BaseModel):
    job_id: str
    task_id: str = ""
    stage: str                # 失败所在阶段
    error: str = ""
    traceback: str = ""
    code: str = ""

    model_config = {"extra": "allow"}


# --- Supervisor job lifecycle payloads ---

class SupervisorJobQueuedData(BaseModel):
    job_id: str
    task_id: str
    role: str
    queued_at: float  # Unix epoch (time.time()) — persisted for replay-safe wait_ms

    model_config = {"extra": "allow"}


class SupervisorJobDequeuedData(BaseModel):
    job_id: str
    reason: Literal["launching", "conditions_lost", "cancelled", "requeue"]
    wait_ms: int
    detail: str = ""

    model_config = {"extra": "allow"}


class SupervisorJobCrashedData(BaseModel):
    job_id: str
    pod_id: str
    exit_code: int
    phase: str = "post_success"

    model_config = {"extra": "allow"}


# --- Agent spawn payloads ---

class JobDescriptor(BaseModel):
    role: str
    sub_goal: str = ""
    after: list[str] = []
    condition: Literal["immediate", "all_completed", "all_terminal", "any_failed"] = "immediate"

    model_config = {"extra": "allow"}


# Backward-compat alias: old code that imports JobRequest still works
JobRequest = JobDescriptor


class AgentJobRequestedData(BaseModel):
    job_id: str
    jobs: list[JobDescriptor]

    model_config = {"extra": "allow"}

    @model_validator(mode="before")
    @classmethod
    def _wrap_legacy_single_job(cls, data: Any) -> Any:
        """If the incoming dict has no 'jobs' key but has 'role', wrap it
        into a single-element jobs list for backward compatibility."""
        if isinstance(data, dict) and "jobs" not in data and "role" in data:
            return {
                "job_id": data["job_id"],
                "jobs": [{
                    "role": data["role"],
                    "sub_goal": data.get("sub_goal", ""),
                    "after": data.get("after", []),
                    "condition": data.get("condition", "immediate"),
                }],
            }
        return data


# --- Tool result payload (with kind field) ---

class AgentToolResultData(BaseModel):
    job_id: str
    tool_name: str
    tool_call_id: str
    success: bool
    output: str
    duration_ms: int | None = None
    kind: Literal["ok", "argument_error", "runtime_error", "timeout", "unknown_tool"] = "ok"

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


# --- Trenni checkpoint payloads ---

class TrenniCheckpointWrittenData(BaseModel):
    cursor: str | None = None
    events_seen: int = 0
    state_json: str = ""
    size_bytes: int = 0
    duration_ms: int = 0

    model_config = {"extra": "allow"}


class TrenniCheckpointFailedData(BaseModel):
    reason: str = ""
    retry_at: float = 0.0

    model_config = {"extra": "allow"}


class TaskCompletedData(BaseModel):
    task_id: str
    goal: str = ""
    bundle: str = ""
    exit_job_id: str | None = None

    model_config = {"extra": "allow"}


class TaskFailedData(BaseModel):
    task_id: str
    goal: str = ""
    bundle: str = ""
    exit_job_id: str | None = None

    model_config = {"extra": "allow"}


class TaskPendingData(BaseModel):
    """Per §2.6: task enters pending state when exit job failed."""
    task_id: str
    exit_job_id: str | None = None
    reason: Literal["exit_failed", "exit_result_invalid"] = "exit_failed"

    model_config = {"extra": "allow"}


class OrchestratorTaskStallRecoveredData(BaseModel):
    task_id: str
    reason: str = ""
    elapsed: float = 0.0
    action: Literal["exit_injected", "diagnostic_only"] = "diagnostic_only"

    model_config = {"extra": "allow"}


def event_data(model: BaseModel) -> dict[str, Any]:
    """Convert a typed payload model to a plain dict for append_event(data=...)."""
    return model.model_dump(exclude_none=False)


# --- Task lifecycle helper functions ---

def task_pending(
    task_id: str,
    exit_job_id: str | None = None,
    reason: Literal["exit_failed", "exit_result_invalid"] = "exit_failed",
) -> dict[str, Any]:
    """Create payload for orchestrator.task.pending event.

    Per §2.6: task enters pending state when exit job failed or result invalid.
    """
    return event_data(TaskPendingData(
        task_id=task_id,
        exit_job_id=exit_job_id,
        reason=reason,
    ))


def task_completed(
    task_id: str,
    goal: str = "",
    bundle: str = "",
    exit_job_id: str | None = None,
) -> dict[str, Any]:
    """Create payload for orchestrator.task.completed event."""
    return event_data(TaskCompletedData(
        task_id=task_id,
        goal=goal,
        bundle=bundle,
        exit_job_id=exit_job_id,
    ))


def task_failed(
    task_id: str,
    goal: str = "",
    bundle: str = "",
    exit_job_id: str | None = None,
) -> dict[str, Any]:
    """Create payload for orchestrator.task.failed event."""
    return event_data(TaskFailedData(
        task_id=task_id,
        goal=goal,
        bundle=bundle,
        exit_job_id=exit_job_id,
    ))
