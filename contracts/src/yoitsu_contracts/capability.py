"""Capability module protocol for yoitsu-v2 bundles.

A bundle's capabilities/*.py module must expose setup() and finalize()
at module level matching this protocol. The Coordinator loads and calls
these functions during the PREPARE and FINALIZE phases of the Job lifecycle.

Example capability (bundle/capabilities/git_workspace.py):

    def setup(*, job_id: str, trenni_url: str, pod_id: str) -> None:
        # Verify workspace is ready, do any Job-side initialization
        ...

    def finalize(*, job_id: str) -> None:
        # Clean up; check for required commits, etc.
        ...
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class CapabilityProtocol(Protocol):
    """Protocol that a bundle capability module must satisfy."""

    def setup(self, *, job_id: str, trenni_url: str, pod_id: str) -> None:
        """Run during PREPARE phase. Raises on failure → Job aborted."""
        ...

    def finalize(self, *, job_id: str) -> None:
        """Run during FINALIZE phase. Raises on failure → runtime.job.failed."""
        ...
