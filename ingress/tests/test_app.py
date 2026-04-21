from __future__ import annotations

import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from ingress.app import app


def _signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class _Response:
    status_code = 202


class _FakeAsyncClient:
    calls: list[tuple[str, str, dict]] = []

    def __init__(self, *, base_url: str):
        self.base_url = base_url

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def post(self, path: str, json: dict):
        self.calls.append((self.base_url, path, json))
        return _Response()


def test_webhook_forwards_event_with_valid_hmac(monkeypatch) -> None:
    secret = "topsecret"
    body = json.dumps(
        {
            "action": "closed",
            "pull_request": {
                "merged": True,
                "html_url": "https://github.com/acme/repo/pull/42",
                "head": {"sha": "abc123"},
            },
        }
    ).encode()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASLOE_URL", "http://pasloe.test")
    monkeypatch.setattr("ingress.app.httpx.AsyncClient", _FakeAsyncClient)
    _FakeAsyncClient.calls.clear()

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
            "/events",
            {
                "source_id": "ingress.github-webhook",
                "type": "ingress.github.received",
                "data": {
                    "kind": "pr_merged",
                    "pr_url": "https://github.com/acme/repo/pull/42",
                    "head_sha": "abc123",
                    "failure_excerpt": None,
                    "github_event": "pull_request",
                    "delivery_id": "delivery-1",
                },
            },
        )
    ]


def test_check_suite_webhook_normalizes_api_pr_url(monkeypatch) -> None:
    secret = "topsecret"
    body = json.dumps(
        {
            "action": "completed",
            "check_suite": {
                "conclusion": "failure",
                "head_sha": "deadbeef",
                "pull_requests": [
                    {
                        "url": "https://api.github.com/repos/acme/repo/pulls/42",
                    }
                ],
            },
        }
    ).encode()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASLOE_URL", "http://pasloe.test")
    monkeypatch.setattr("ingress.app.httpx.AsyncClient", _FakeAsyncClient)
    _FakeAsyncClient.calls.clear()

    with TestClient(app) as client:
        response = client.post(
            "/github/webhook",
            content=body,
            headers={
                "content-type": "application/json",
                "x-github-event": "check_suite",
                "x-github-delivery": "delivery-3",
                "x-hub-signature-256": _signature(secret, body),
            },
        )

    assert response.status_code == 202
    assert response.json() == {"status": "forwarded"}
    assert _FakeAsyncClient.calls == [
        (
            "http://pasloe.test",
            "/events",
            {
                "source_id": "ingress.github-webhook",
                "type": "ingress.github.received",
                "data": {
                    "kind": "ci_failed",
                    "pr_url": "https://github.com/acme/repo/pull/42",
                    "head_sha": "deadbeef",
                    "failure_excerpt": "failure",
                    "github_event": "check_suite",
                    "delivery_id": "delivery-3",
                },
            },
        )
    ]


def test_pull_request_synchronize_without_reliable_conflict_signal_is_ignored(monkeypatch) -> None:
    secret = "topsecret"
    body = json.dumps(
        {
            "action": "synchronize",
            "pull_request": {
                "html_url": "https://github.com/acme/repo/pull/42",
                "head": {"sha": "abc123"},
            },
        }
    ).encode()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASLOE_URL", "http://pasloe.test")
    monkeypatch.setattr("ingress.app.httpx.AsyncClient", _FakeAsyncClient)
    _FakeAsyncClient.calls.clear()

    with TestClient(app) as client:
        response = client.post(
            "/github/webhook",
            content=body,
            headers={
                "content-type": "application/json",
                "x-github-event": "pull_request",
                "x-github-delivery": "delivery-4",
                "x-hub-signature-256": _signature(secret, body),
            },
        )

    assert response.status_code == 202
    assert response.json() == {"status": "ignored"}
    assert _FakeAsyncClient.calls == []


def test_webhook_rejects_invalid_hmac(monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "topsecret")
    monkeypatch.setenv("PASLOE_URL", "http://pasloe.test")
    _FakeAsyncClient.calls.clear()

    with TestClient(app) as client:
        response = client.post(
            "/github/webhook",
            json={
                "action": "closed",
                "pull_request": {
                    "merged": True,
                    "html_url": "https://github.com/acme/repo/pull/42",
                },
            },
            headers={
                "x-github-event": "pull_request",
                "x-github-delivery": "delivery-2",
                "x-hub-signature-256": "sha256=wrong",
            },
        )

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid signature"}
    assert _FakeAsyncClient.calls == []
