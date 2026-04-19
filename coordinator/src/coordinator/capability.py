"""Capability module — thin re-export from yoitsu_contracts.capability.

The single authoritative source for CapabilityContext, CapabilityResult,
EventSpec, CapabilityError, CapabilityProtocol, and all loader/runner
functions is `yoitsu_contracts.capability`. Bundle capabilities MUST import
from `yoitsu_contracts.capability`, never from `coordinator.capability`.

This module exists only as a backward-compatible convenience for internal
coordinator code. New code should import directly from contracts.
"""

from __future__ import annotations

from yoitsu_contracts.capability import (
    CapabilityContext,
    CapabilityError,
    CapabilityProtocol,
    CapabilityResult,
    EventSpec,
    load_capabilities,
    run_capability_finalize,
    run_capability_setup,
)

__all__ = [
    "CapabilityContext",
    "CapabilityError",
    "CapabilityProtocol",
    "CapabilityResult",
    "EventSpec",
    "load_capabilities",
    "run_capability_finalize",
    "run_capability_setup",
]
