"""yoitsu-contracts: shared types for yoitsu-v2."""

from yoitsu_contracts.bundle import JobSpec, context_provider, role, tool
from yoitsu_contracts.client import PasloeClient
from yoitsu_contracts.config import LLMConfig, PasloeConfig, RunnerConfig
from yoitsu_contracts.events import (
    BaseEvent,
    BaseTrace,
    JobCompletedEvent,
    JobFailedEvent,
    JobStartedEvent,
    LLMRequestTrace,
    LLMResponseTrace,
    SpawnRequestTrace,
    StageTransitionTrace,
    ToolCalledTrace,
    ToolResultTrace,
)

__all__ = [
    "JobSpec", "role", "tool", "context_provider",
    "PasloeClient",
    "LLMConfig", "PasloeConfig", "RunnerConfig",
    "BaseEvent", "BaseTrace",
    "JobStartedEvent", "JobCompletedEvent", "JobFailedEvent",
    "LLMRequestTrace", "LLMResponseTrace",
    "ToolCalledTrace", "ToolResultTrace",
    "StageTransitionTrace", "SpawnRequestTrace",
]
