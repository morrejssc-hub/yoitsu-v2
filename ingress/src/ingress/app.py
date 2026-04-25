from __future__ import annotations

import hashlib
import hmac
import os
import re

import httpx
from fastapi import FastAPI, HTTPException, Request, status

app = FastAPI(title="Yoitsu Ingress")

_PUSH_KEY_CACHE: dict[str, str] = {}


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _source_id() -> str:
    return _env("GITHUB_WEBHOOK_SOURCE_ID", "github-main")


def _normalized_source_env(source_id: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9]", "_", source_id).upper()
    return f"PASLOE_PUSH_KEY_{normalized}"


def _configured_push_key(source_id: str) -> str:
    return (
        _env(_normalized_source_env(source_id))
        or _env("PASLOE_GITHUB_PUSH_KEY")
    )


def _source_metadata() -> dict[str, str]:
    metadata = {
        "component": "ingress",
        "kind": "github_webhook",
        "github_secret": _github_secret(),
        "base_branch": _env("GITHUB_WEBHOOK_BASE_BRANCH", "main"),
    }
    allowed_repo = _env("GITHUB_WEBHOOK_ALLOWED_REPO")
    if allowed_repo:
        metadata["allowed_repo"] = allowed_repo
    return metadata


def _github_secret() -> str:
    secret = _env("GITHUB_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="GitHub webhook secret is not configured")
    return secret


async def _source_push_key(client: httpx.AsyncClient, source_id: str) -> str:
    cached = _PUSH_KEY_CACHE.get(source_id)
    if cached:
        return cached

    configured = _configured_push_key(source_id)
    if configured:
        _PUSH_KEY_CACHE[source_id] = configured
        return configured

    registration_key = _env("PASLOE_SOURCE_REGISTRATION_KEY")
    if not registration_key:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Pasloe source registration key is not configured")

    response = await client.post(
        "/sources",
        json={
            "source_id": source_id,
            "metadata": _source_metadata(),
            "allowed_event_types": ["evolution.candidate.produced"],
            "allowed_type_prefixes": [],
        },
        headers={"Authorization": f"Bearer {registration_key}"},
    )
    if response.status_code >= 400:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Pasloe source registration failed")

    push_key = str(response.json().get("push_key") or "")
    if not push_key:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Pasloe source registration returned no push key")
    _PUSH_KEY_CACHE[source_id] = push_key
    os.environ[_normalized_source_env(source_id)] = push_key
    return push_key


def _verify_github_signature(body: bytes, signature: str) -> None:
    expected = "sha256=" + hmac.new(_github_secret().encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature")


@app.post("/github/webhook", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(request: Request) -> dict[str, str]:
    body = await request.body()
    _verify_github_signature(body, request.headers.get("x-hub-signature-256", ""))

    source_id = _source_id()
    pasloe_url = _env("PASLOE_URL")
    if not pasloe_url:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Pasloe URL is not configured")

    async with httpx.AsyncClient(base_url=pasloe_url.rstrip("/")) as client:
        push_key = await _source_push_key(client, source_id)
        response = await client.post(
            f"/webhooks/github/{source_id}",
            content=body,
            headers={
                "Authorization": f"Bearer {push_key}",
                "Content-Type": request.headers.get("content-type", "application/json"),
                "X-Hub-Signature-256": request.headers.get("x-hub-signature-256", ""),
                "X-GitHub-Event": request.headers.get("x-github-event", ""),
                "X-GitHub-Delivery": request.headers.get("x-github-delivery", ""),
            },
        )
    if response.status_code >= 400:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Pasloe forwarding failed")
    return {"status": "forwarded"}


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8090")))


if __name__ == "__main__":
    main()
