"""Synchronous Pasloe HTTP client.

Lives in contracts/ so the runner can import it without creating a circular
dependency on the pasloe package.
"""

from __future__ import annotations

import json
from typing import Any

import httpx


class PasloeClient:
    """Thin synchronous HTTP client for Pasloe v2.

    If base_url is empty, all methods are no-ops (useful for offline runs).
    """

    def __init__(self, base_url: str, source_id: str = "runner") -> None:
        self._base_url = base_url.rstrip("/")
        self._source_id = source_id
        self._client: httpx.Client | None = None
        if base_url:
            self._client = httpx.Client(
                base_url=self._base_url,
                timeout=10.0,
                headers={"Content-Type": "application/json"},
            )

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def append_event(self, type_: str, *, job_id: str, data: dict) -> str:
        """Append a lifecycle event. Returns the assigned id."""
        if not self._client:
            return ""
        resp = self._client.post("/events", content=json.dumps({
            "source_id": self._source_id,
            "type": type_,
            "job_id": job_id,
            "data": data,
        }))
        resp.raise_for_status()
        return resp.json()["id"]

    def append_trace(self, type_: str, *, job_id: str, data: dict) -> str:
        """Append a trace record. Returns the assigned id."""
        if not self._client:
            return ""
        resp = self._client.post("/traces", content=json.dumps({
            "source_id": self._source_id,
            "type": type_,
            "job_id": job_id,
            "data": data,
        }))
        resp.raise_for_status()
        return resp.json()["id"]

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def poll_events(
        self,
        *,
        cursor: str | None = None,
        limit: int = 100,
        type_prefix: str | None = None,
    ) -> tuple[list[dict], str | None]:
        """Poll for new events since cursor. Returns (events, new_cursor)."""
        if not self._client:
            return [], None
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        if type_prefix:
            params["type_prefix"] = type_prefix
        resp = self._client.get("/events", params=params)
        resp.raise_for_status()
        body = resp.json()
        return body["items"], body.get("cursor")

    def query_traces(
        self,
        *,
        job_id: str,
        type_prefix: str | None = None,
        limit: int = 1000,
    ) -> list[dict]:
        """Query traces for a job."""
        if not self._client:
            return []
        params: dict[str, Any] = {"job_id": job_id, "limit": limit}
        if type_prefix:
            params["type_prefix"] = type_prefix
        resp = self._client.get("/traces", params=params)
        resp.raise_for_status()
        return resp.json()["items"]

    def close(self) -> None:
        if self._client:
            self._client.close()

    def __enter__(self) -> "PasloeClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
