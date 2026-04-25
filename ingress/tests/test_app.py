from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from fastapi.testclient import TestClient

import ingress.app as ingress_app
from ingress.app import app


def _signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class _Response:
    def __init__(self, status_code: int = 202, body: dict[str, Any] | None = None) -> None:
        self.status_code = status_code
        self._body = body or {}

    def json(self) -> dict[str, Any]:
        return self._body


class _FakeAsyncClient:
    calls: list[tuple[str, str, dict[str, Any]]] = []
    content_calls: list[tuple[str, str, bytes, dict[str, str]]] = []

    def __init__(self, *, base_url: str):
        self.base_url = base_url

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def post(
        self,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
    ):
        if json is not None:
            self.calls.append((self.base_url, path, json))
            return _Response(201, {"push_key": "psk_registered"})
        self.content_calls.append((self.base_url, path, content or b"", headers or {}))
        return _Response(200, {"id": "evt_1", "ts": "2026-04-25T00:00:00+00:00"})


def _reset(monkeypatch) -> None:
    ingress_app._PUSH_KEY_CACHE.clear()
    for name in (
        "GITHUB_WEBHOOK_SOURCE_ID",
        "GITHUB_WEBHOOK_ALLOWED_REPO",
        "GITHUB_WEBHOOK_BASE_BRANCH",
        "PASLOE_PUSH_KEY_GITHUB_MAIN",
        "PASLOE_GITHUB_PUSH_KEY",
        "PASLOE_SOURCE_REGISTRATION_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    _FakeAsyncClient.calls.clear()
    _FakeAsyncClient.content_calls.clear()


def test_health() -> None:
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_webhook_registers_source_and_forwards_raw_payload(monkeypatch) -> None:
    _reset(monkeypatch)
    secret = "topsecret"
    body = json.dumps(
        {
            "action": "closed",
            "repository": {"full_name": "acme/repo"},
            "pull_request": {
                "merged": True,
                "html_url": "https://github.com/acme/repo/pull/42",
                "merge_commit_sha": "a" * 40,
                "base": {"ref": "main", "repo": {"full_name": "acme/repo"}},
                "head": {"sha": "b" * 40},
            },
        }
    ).encode()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("GITHUB_WEBHOOK_ALLOWED_REPO", "acme/repo")
    monkeypatch.setenv("PASLOE_SOURCE_REGISTRATION_KEY", "registration-key")
    monkeypatch.setenv("PASLOE_URL", "http://pasloe.test")
    monkeypatch.setattr("ingress.app.httpx.AsyncClient", _FakeAsyncClient)

    with TestClient(app) as client:
        response = client.post(
            "/github/webhook",
            content=body,
            headers={
                "content-type": "application/json",
                "x-github-event": "pull_request",
                "x-github-delivery": "delivery-1",
                "x-hub-signature-256": _signature(secret, body),
            },
        )

    assert response.status_code == 202
    assert response.json() == {"status": "forwarded"}
    assert _FakeAsyncClient.calls == [
        (
            "http://pasloe.test",
            "/sources",
            {
                "source_id": "github-main",
                "metadata": {
                    "component": "ingress",
                    "kind": "github_webhook",
                    "github_secret": "topsecret",
                    "base_branch": "main",
                    "allowed_repo": "acme/repo",
                },
                "allowed_event_types": ["evolution.candidate.produced"],
                "allowed_type_prefixes": [],
            },
        )
    ]
    assert _FakeAsyncClient.content_calls == [
        (
            "http://pasloe.test",
            "/webhooks/github/github-main",
            body,
            {
                "Authorization": "Bearer psk_registered",
                "Content-Type": "application/json",
                "X-Hub-Signature-256": _signature(secret, body),
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "delivery-1",
            },
        )
    ]


def test_webhook_uses_configured_push_key_without_registration(monkeypatch) -> None:
    _reset(monkeypatch)
    secret = "topsecret"
    body = json.dumps({"action": "opened"}).encode()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASLOE_URL", "http://pasloe.test")
    monkeypatch.setenv("PASLOE_PUSH_KEY_GITHUB_MAIN", "psk_existing")
    monkeypatch.setattr("ingress.app.httpx.AsyncClient", _FakeAsyncClient)

    with TestClient(app) as client:
        response = client.post(
            "/github/webhook",
            content=body,
            headers={
                "content-type": "application/json",
                "x-github-event": "pull_request",
                "x-github-delivery": "delivery-2",
                "x-hub-signature-256": _signature(secret, body),
            },
        )

    assert response.status_code == 202
    assert _FakeAsyncClient.calls == []
    assert _FakeAsyncClient.content_calls[0][3]["Authorization"] == "Bearer psk_existing"


def test_webhook_rejects_invalid_hmac(monkeypatch) -> None:
    _reset(monkeypatch)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "topsecret")
    monkeypatch.setenv("PASLOE_URL", "http://pasloe.test")
    monkeypatch.setattr("ingress.app.httpx.AsyncClient", _FakeAsyncClient)

    with TestClient(app) as client:
        response = client.post(
            "/github/webhook",
            json={"action": "closed"},
            headers={
                "x-github-event": "pull_request",
                "x-github-delivery": "delivery-3",
                "x-hub-signature-256": "sha256=wrong",
            },
        )

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid signature"}
    assert _FakeAsyncClient.calls == []
    assert _FakeAsyncClient.content_calls == []


def test_webhook_requires_registration_or_push_key(monkeypatch) -> None:
    _reset(monkeypatch)
    secret = "topsecret"
    body = json.dumps({"action": "opened"}).encode()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASLOE_URL", "http://pasloe.test")
    monkeypatch.setattr("ingress.app.httpx.AsyncClient", _FakeAsyncClient)

    with TestClient(app) as client:
        response = client.post(
            "/github/webhook",
            content=body,
            headers={
                "x-github-event": "pull_request",
                "x-github-delivery": "delivery-4",
                "x-hub-signature-256": _signature(secret, body),
            },
        )

    assert response.status_code == 503
    assert response.json() == {"detail": "Pasloe source registration key is not configured"}
    assert _FakeAsyncClient.calls == []
    assert _FakeAsyncClient.content_calls == []
