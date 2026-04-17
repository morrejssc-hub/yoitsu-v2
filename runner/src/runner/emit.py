"""TraceEmitter — synchronous event/trace emission to Pasloe.

If the Pasloe URL is empty, all methods are no-ops so the runner
works offline without any changes.
"""

from __future__ import annotations

from yoitsu_contracts.client import PasloeClient
from yoitsu_contracts.config import PasloeConfig


class TraceEmitter:
    """Thin wrapper around PasloeClient with a clean emit interface."""

    def __init__(self, config: PasloeConfig) -> None:
        self._client = PasloeClient(config.url, source_id=config.source_id)

    def emit_event(self, type_: str, *, job_id: str, data: dict) -> None:
        """Emit a lifecycle event (goes to the events table)."""
        try:
            self._client.append_event(type_, job_id=job_id, data=data)
        except Exception:
            pass  # never let emit failures kill the job

    def emit_trace(self, type_: str, *, job_id: str, data: dict) -> None:
        """Emit a trace record (goes to the traces table)."""
        try:
            self._client.append_trace(type_, job_id=job_id, data=data)
        except Exception:
            pass

    def close(self) -> None:
        self._client.close()
