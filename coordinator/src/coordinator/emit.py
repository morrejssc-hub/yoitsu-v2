"""Coordinator event emitter wrapping PasloeClient."""

from __future__ import annotations

from loguru import logger
from yoitsu_contracts.client import PasloeClient


class CoordinatorEmitter:
    def __init__(self, pasloe_url: str, source_id: str) -> None:
        self._client = PasloeClient(pasloe_url, source_id=source_id)
        if pasloe_url:
            self._client.register_source(
                metadata={"component": "coordinator"},
                allowed_type_prefixes=["coordinator."],
            )

    def emit(self, event_type: str, data: dict) -> str:
        """Emit an event to Pasloe. Returns event id."""
        try:
            return self._client.append_event(event_type, data=data)
        except Exception as exc:
            logger.warning(f"Failed to emit {event_type}: {exc}")
            return ""

    def close(self) -> None:
        self._client.close()
