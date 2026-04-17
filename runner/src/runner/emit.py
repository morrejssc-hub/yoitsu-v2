"""TraceEmitter — synchronous event emission to Pasloe.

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
        """Emit an event. job_id is merged into data for domain detail extraction."""
        try:
            self._client.append_event(type_, data={**data, "job_id": job_id})
        except Exception:
            pass  # never let emit failures kill the job

    def close(self) -> None:
        self._client.close()
