"""Thin async proxy for Pasloe read endpoints."""
from __future__ import annotations

import httpx


class PasloeProxy:
    def __init__(self, pasloe_url: str) -> None:
        self._client = httpx.AsyncClient(base_url=pasloe_url.rstrip("/"), timeout=15.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, params: dict) -> object:
        clean = {k: v for k, v in params.items() if v is not None}
        resp = await self._client.get(path, params=clean)
        resp.raise_for_status()
        return resp.json()
