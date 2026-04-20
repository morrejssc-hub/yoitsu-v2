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

    def append_event(self, type_: str, *, data: dict) -> str:
        """Append an event. Returns the assigned id."""
        if not self._client:
            return ""
        resp = self._client.post("/events", content=json.dumps({
            "source_id": self._source_id,
            "type": type_,
            "data": data,
        }))
        resp.raise_for_status()
        return resp.json()["id"]

    def register_source(self, *, metadata: dict | None = None) -> None:
        """Register this client's source_id with Pasloe."""
        if not self._client:
            return
        resp = self._client.post("/sources", content=json.dumps({
            "source_id": self._source_id,
            "metadata": metadata or {},
        }))
        resp.raise_for_status()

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

    def find_latest_event(self, type_: str) -> dict | None:
        """Return the most recent event of a given type, or None."""
        if not self._client:
            return None
        resp = self._client.get("/events", params={"type": type_, "limit": 1, "reverse": "true"})
        resp.raise_for_status()
        items = resp.json().get("items", [])
        return items[0] if items else None

    def query_job_events(self, job_id: str) -> list[dict]:
        """Return all detail_jobs records for a given job_id."""
        if not self._client:
            return []
        resp = self._client.get("/jobs", params={"job_id": job_id, "limit": 200})
        resp.raise_for_status()
        return resp.json()

    def get_all_job_events(self, job_id: str, limit: int = 500) -> list[dict]:
        """Return all raw events with data.job_id == job_id (paginated internally)."""
        if not self._client:
            return []
        results: list[dict] = []
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {"job_id": job_id, "limit": min(limit, 200)}
            if cursor:
                params["cursor"] = cursor
            resp = self._client.get("/events", params=params)
            resp.raise_for_status()
            body = resp.json()
            results.extend(body["items"])
            cursor = body.get("cursor")
            if not cursor or len(results) >= limit:
                break
        return results[:limit]

    def get_job_terminal(self, job_id: str) -> dict:
        """Return synthesized terminal state for a job_id."""
        if not self._client:
            return {"state": "indeterminate", "cause": None}
        resp = self._client.get(f"/jobs/{job_id}/terminal")
        resp.raise_for_status()
        return resp.json()

    def close(self) -> None:
        if self._client:
            self._client.close()

    def __enter__(self) -> "PasloeClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
