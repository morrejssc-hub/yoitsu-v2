"""Capability module protocol for yoitsu-v2 bundles.

Capability Contract (per event-taxonomy.md §5.2):
  - setup(ctx: CapabilityContext) -> CapabilityResult
  - finalize(ctx: CapabilityContext) -> CapabilityResult

Capabilities return events for coordinator to emit, decoupling them from
the emitter infrastructure. Failures are signaled via result.ok=False,
with error message and optional events (e.g., capability.failed).

A bundle's capabilities/*.py module must expose setup() and finalize()
at module level.

Example capability:

    from yoitsu_contracts.capability import CapabilityContext, CapabilityResult, EventSpec

    def setup(ctx: CapabilityContext) -> CapabilityResult:
        return CapabilityResult(ok=True, events=[
            EventSpec(type="coordinator.capability.completed", data={
                "job_id": ctx.job_id, "name": "git", "phase": "setup",
            })
        ])

    def finalize(ctx: CapabilityContext) -> CapabilityResult:
        return CapabilityResult(ok=True, events=[
            EventSpec(type="coordinator.capability.completed", data={
                "job_id": ctx.job_id, "name": "git", "phase": "finalize",
                "details": {"commit_sha": "abc123"},
            })
        ])
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol, runtime_checkable

from loguru import logger


# ---------------------------------------------------------------------------
# Data contracts
# ---------------------------------------------------------------------------

@dataclass
class EventSpec:
    """Event specification for coordinator to emit."""
    type: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class CapabilityContext:
    """Context passed to capability setup/finalize functions.

    Provides all necessary context for capabilities to operate without
    needing direct access to Trenni emitter or other coordinator internals.
    """
    job_id: str
    trenni_url: str
    pod_token: str
    bundle_path: Path
    workspace_path: Path
    role: str
    task_id: str = ""
    goal: str = ""

    # Repo URLs for capabilities that need them (e.g., git capability)
    bundle_repo: str = ""
    workspace_repo: str = ""

    # Additional metadata capabilities may need
    bundle_sha: str = ""
    task_env_ref: dict[str, Any] | None = None
    agent_result: Any = None  # AgentResult type, only available in finalize


@dataclass
class CapabilityResult:
    """Result returned by capability setup/finalize functions.

    ok=True: capability succeeded, events should be emitted
    ok=False: capability failed, error message required, coordinator will
              emit capability.failed and raise CapabilityError
    """
    ok: bool
    events: list[EventSpec] = field(default_factory=list)
    error: str | None = None


class CapabilityError(RuntimeError):
    """Raised when a capability reports failure (result.ok=False)."""

    def __init__(self, capability_name: str, error: str, events: list[EventSpec]) -> None:
        super().__init__(f"Capability {capability_name!r} failed: {error}")
        self.capability_name = capability_name
        self.error = error
        self.events = events


_CANONICAL_CAPABILITY_TYPES = frozenset({
    "coordinator.capability.completed",
    "coordinator.capability.failed",
})


def _validate_capability_events(
    capability_name: str,
    phase: str,
    events: list[EventSpec],
) -> None:
    """Reject EventSpecs whose type is not canonical (see event-taxonomy.md §3.5)."""
    bad = [e.type for e in events if e.type not in _CANONICAL_CAPABILITY_TYPES]
    if bad:
        raise ValueError(
            f"Capability {capability_name!r} ({phase}) emitted non-canonical "
            f"event type(s) {bad!r}; allowed: {sorted(_CANONICAL_CAPABILITY_TYPES)}. "
            "Use data.name / data.details to encode sub-semantics."
        )


@runtime_checkable
class CapabilityProtocol(Protocol):
    """Protocol that a bundle capability module must satisfy."""

    def setup(self, ctx: CapabilityContext) -> CapabilityResult:
        """Run during PREPARE phase. Returns CapabilityResult."""
        ...

    def finalize(self, ctx: CapabilityContext) -> CapabilityResult:
        """Run during FINALIZE phase. Returns CapabilityResult."""
        ...


# ---------------------------------------------------------------------------
# Loader & runner
# ---------------------------------------------------------------------------

def load_capabilities(bundle_path: Path, names: list[str]) -> list[ModuleType]:
    """Load capability modules from bundle/capabilities/. Returns list in order.

    All capabilities are loaded from the bundle, ensuring they are versioned
    together with the bundle SHA. Coordinator does NOT provide any built-in
    capabilities to avoid implicit version drift.
    """
    caps_dir = bundle_path / "capabilities"
    modules = []
    for name in names:
        cap_file = caps_dir / f"{name}.py"
        if not cap_file.exists():
            raise FileNotFoundError(
                f"Capability {name!r} not found at {cap_file}"
            )
        module = _load_module(cap_file, f"_cap_{name}")
        if not hasattr(module, "setup") or not hasattr(module, "finalize"):
            raise AttributeError(
                f"Capability {name!r} must expose setup() and finalize() at module level"
            )
        modules.append(module)
        logger.debug(f"Loaded capability: {name}")
    return modules


def run_capability_setup(
    caps: list[ModuleType],
    ctx: CapabilityContext,
) -> list[EventSpec]:
    """Run setup() on each capability, collect events.

    Returns list of events for coordinator to emit.
    Raises CapabilityError on first failure, with events for coordinator
    to emit (including capability.failed).
    """
    all_events: list[EventSpec] = []
    for cap in caps:
        name = getattr(cap, "__name__", "?").replace("_cap_", "")
        logger.info(f"Running capability setup: {name}")
        try:
            result = cap.setup(ctx)
        except Exception as exc:
            # Legacy capability that raises instead of returning result
            logger.error(f"Capability {name!r} raised exception: {exc}")
            error_event = EventSpec(
                type="coordinator.capability.failed",
                data={
                    "job_id": ctx.job_id,
                    "name": name,
                    "phase": "setup",
                    "error": str(exc),
                },
            )
            all_events.append(error_event)
            raise CapabilityError(name, str(exc), all_events) from exc

        if not isinstance(result, CapabilityResult):
            # Legacy capability returning None
            logger.warning(
                f"Capability {name!r} did not return CapabilityResult, "
                "assuming success (legacy contract)"
            )
            continue

        try:
            _validate_capability_events(name, "setup", result.events)
        except ValueError as exc:
            logger.error(str(exc))
            error_event = EventSpec(
                type="coordinator.capability.failed",
                data={
                    "job_id": ctx.job_id,
                    "name": name,
                    "phase": "setup",
                    "error": f"non_canonical_event_type: {exc}",
                },
            )
            all_events.append(error_event)
            raise CapabilityError(name, str(exc), all_events) from exc

        all_events.extend(result.events)

        if not result.ok:
            logger.error(f"Capability {name!r} setup failed: {result.error}")
            error_event = EventSpec(
                type="coordinator.capability.failed",
                data={
                    "job_id": ctx.job_id,
                    "name": name,
                    "phase": "setup",
                    "error": result.error or "Unknown error",
                },
            )
            all_events.append(error_event)
            raise CapabilityError(name, result.error or "Unknown error", all_events)

    return all_events


def run_capability_finalize(
    caps: list[ModuleType],
    ctx: CapabilityContext,
) -> list[EventSpec]:
    """Run finalize() on each capability, collect events.

    Returns list of events for coordinator to emit.
    Raises CapabilityError on first failure, with events for coordinator
    to emit (including capability.failed).
    """
    all_events: list[EventSpec] = []
    for cap in caps:
        name = getattr(cap, "__name__", "?").replace("_cap_", "")
        logger.info(f"Running capability finalize: {name}")
        try:
            result = cap.finalize(ctx)
        except Exception as exc:
            # Legacy capability that raises instead of returning result
            logger.error(f"Capability {name!r} raised exception: {exc}")
            error_event = EventSpec(
                type="coordinator.capability.failed",
                data={
                    "job_id": ctx.job_id,
                    "name": name,
                    "phase": "finalize",
                    "error": str(exc),
                },
            )
            all_events.append(error_event)
            raise CapabilityError(name, str(exc), all_events) from exc

        if not isinstance(result, CapabilityResult):
            # Legacy capability returning None
            logger.warning(
                f"Capability {name!r} did not return CapabilityResult, "
                "assuming success (legacy contract)"
            )
            continue

        try:
            _validate_capability_events(name, "finalize", result.events)
        except ValueError as exc:
            logger.error(str(exc))
            error_event = EventSpec(
                type="coordinator.capability.failed",
                data={
                    "job_id": ctx.job_id,
                    "name": name,
                    "phase": "finalize",
                    "error": f"non_canonical_event_type: {exc}",
                },
            )
            all_events.append(error_event)
            raise CapabilityError(name, str(exc), all_events) from exc

        all_events.extend(result.events)

        if not result.ok:
            logger.error(f"Capability {name!r} finalize failed: {result.error}")
            error_event = EventSpec(
                type="coordinator.capability.failed",
                data={
                    "job_id": ctx.job_id,
                    "name": name,
                    "phase": "finalize",
                    "error": result.error or "Unknown error",
                },
            )
            all_events.append(error_event)
            raise CapabilityError(name, result.error or "Unknown error", all_events)

    return all_events


def _load_module(path: Path, module_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module
