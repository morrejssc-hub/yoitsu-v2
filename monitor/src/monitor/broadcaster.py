"""Background task: polls Pasloe /events and fans out to SSE client queues."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)


class Broadcaster:
    def __init__(self, pasloe_url: str) -> None:
        self._url = pasloe_url.rstrip("/")
        self._subscribers: set[asyncio.Queue] = set()
        self._task: asyncio.Task | None = None
        self._client: httpx.AsyncClient | None = None

    async def start(self) -> None:
        self._client = httpx.AsyncClient(base_url=self._url, timeout=10.0)
        self._task = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._client:
            await self._client.aclose()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    async def _poll_loop(self) -> None:
        since = datetime.now(timezone.utc).isoformat()
        cursor: str | None = None

        while True:
            try:
                params: dict = {"limit": 500}
                if cursor:
                    params["cursor"] = cursor
                else:
                    params["since"] = since

                assert self._client is not None
                resp = await self._client.get("/events", params=params)
                resp.raise_for_status()
                body = resp.json()
                items: list[dict] = body.get("items") or []
                new_cursor: str | None = body.get("cursor")

                if new_cursor:
                    cursor = new_cursor
                elif items:
                    last = items[-1]
                    cursor = f"{last['ts']}|{last['id']}"

                if items:
                    dead: list[asyncio.Queue] = []
                    for item in items:
                        msg = json.dumps(item)
                        for q in list(self._subscribers):
                            try:
                                q.put_nowait(msg)
                            except asyncio.QueueFull:
                                if q not in dead:
                                    dead.append(q)
                    for q in dead:
                        self._subscribers.discard(q)

                await asyncio.sleep(1.0)

            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("broadcaster poll error: %s", exc)
                await asyncio.sleep(2.0)
