from __future__ import annotations

import hashlib
import hmac
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pasloe import api
from pasloe.database import get_session


class _Db:
    async def commit(self) -> None:
        pass


def _app(db: object) -> FastAPI:
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[get_session] = lambda: db
    return app


def test_register_source_requires_registration_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "_settings", lambda: SimpleNamespace(
        source_registration_key="reg",
        source_key_secret="secret",
    ))

    response = TestClient(_app(_Db())).post("/sources", json={"source_id": "github"})

    assert response.status_code == 401


def test_register_source_returns_plaintext_key_but_stores_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}
    monkeypatch.setattr(api, "_settings", lambda: SimpleNamespace(
        source_registration_key="reg",
        source_key_secret="secret",
    ))

    async def fake_upsert_source(db, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(api, "upsert_source", fake_upsert_source)

    response = TestClient(_app(_Db())).post(
        "/sources",
        json={
            "source_id": "github",
            "metadata": {"kind": "github_webhook"},
            "allowed_event_types": ["evolution.candidate.produced"],
        },
        headers={"Authorization": "Bearer reg"},
    )

    assert response.status_code == 201
    push_key = response.json()["push_key"]
    assert push_key.startswith("psk_")
    assert captured["source_id"] == "github"
    assert captured["push_key_hash"] != push_key
    assert captured["push_key_hash"].startswith("hmac-sha256:")


def test_register_source_requires_source_key_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api, "_settings", lambda: SimpleNamespace(
        source_registration_key="reg",
        source_key_secret="",
    ))

    response = TestClient(_app(_Db())).post(
        "/sources",
        json={"source_id": "github"},
        headers={"Authorization": "Bearer reg"},
    )

    assert response.status_code == 503


def test_post_event_derives_source_from_push_key_and_ignores_body_source_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = SimpleNamespace(
        id="trusted-source",
        enabled=True,
        allowed_event_types=["trigger.manual.received"],
        allowed_type_prefixes=[],
    )
    captured: dict = {}
    monkeypatch.setattr(api, "_settings", lambda: SimpleNamespace(
        source_registration_key="reg",
        source_key_secret="secret",
    ))

    async def fake_authenticate_source(db, authorization):
        assert authorization == "Bearer psk_good"
        return source

    async def fake_append_event(db, *, source_id, type_, data):
        captured.update({"source_id": source_id, "type": type_, "data": data})
        return "evt-1", SimpleNamespace(isoformat=lambda: "2026-04-25T00:00:00+00:00")

    monkeypatch.setattr(api, "_authenticate_source", fake_authenticate_source)
    monkeypatch.setattr(api, "append_event", fake_append_event)

    response = TestClient(_app(_Db())).post(
        "/events",
        json={
            "type": "trigger.manual.received",
            "data": {"goal": "x"},
        },
        headers={"Authorization": "Bearer psk_good"},
    )

    assert response.status_code == 201
    assert captured["source_id"] == "trusted-source"


def test_post_event_rejects_disallowed_event_type(monkeypatch: pytest.MonkeyPatch) -> None:
    source = SimpleNamespace(
        id="trusted-source",
        enabled=True,
        allowed_event_types=[],
        allowed_type_prefixes=["coordinator."],
    )
    monkeypatch.setattr(api, "_settings", lambda: SimpleNamespace(
        source_registration_key="reg",
        source_key_secret="secret",
    ))

    async def fake_authenticate_source(db, authorization):
        return source

    monkeypatch.setattr(api, "_authenticate_source", fake_authenticate_source)

    response = TestClient(_app(_Db())).post(
        "/events",
        json={"type": "trigger.manual.received", "data": {}},
        headers={"Authorization": "Bearer psk_good"},
    )

    assert response.status_code == 403


def test_github_webhook_writes_evolution_candidate_without_ingress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = SimpleNamespace(
        id="github-main",
        enabled=True,
        metadata_={
            "kind": "github_webhook",
            "github_secret": "hook-secret",
            "allowed_repo": "acme/yoitsu",
            "base_branch": "main",
        },
        allowed_event_types=["evolution.candidate.produced"],
        allowed_type_prefixes=[],
    )
    captured: dict = {}

    async def fake_authenticate_source(db, authorization):
        return source

    async def fake_find_event_by_delivery(db, *, source_id, type_, delivery_id):
        return None

    async def fake_append_event(db, *, source_id, type_, data):
        captured.update({"source_id": source_id, "type": type_, "data": data})
        return "evt-candidate", SimpleNamespace(isoformat=lambda: "2026-04-25T00:00:00+00:00")

    monkeypatch.setattr(api, "_authenticate_source", fake_authenticate_source)
    monkeypatch.setattr(api, "find_event_by_delivery", fake_find_event_by_delivery)
    monkeypatch.setattr(api, "append_event", fake_append_event)

    payload = {
        "action": "closed",
        "repository": {"full_name": "acme/yoitsu"},
        "pull_request": {
            "merged": True,
            "html_url": "https://github.com/acme/yoitsu/pull/42",
            "base": {
                "ref": "main",
                "sha": "a" * 40,
                "repo": {"full_name": "acme/yoitsu"},
            },
            "head": {"sha": "b" * 40, "ref": "worker-branch"},
            "merge_commit_sha": "c" * 40,
        },
    }
    raw = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(b"hook-secret", raw, hashlib.sha256).hexdigest()

    response = TestClient(_app(_Db())).post(
        "/webhooks/github/github-main",
        content=raw,
        headers={
            "Authorization": "Bearer psk_good",
            "Content-Type": "application/json",
            "X-Hub-Signature-256": signature,
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "delivery-1",
        },
    )

    assert response.status_code == 200
    assert captured["source_id"] == "github-main"
    assert captured["type"] == "evolution.candidate.produced"
    assert "parent_sha" not in captured["data"]
    assert captured["data"]["child_sha"] == "c" * 40
    assert captured["data"]["delivery_id"] == "delivery-1"


def test_github_webhook_rejects_bad_signature(monkeypatch: pytest.MonkeyPatch) -> None:
    source = SimpleNamespace(
        id="github-main",
        enabled=True,
        metadata_={"kind": "github_webhook", "github_secret": "hook-secret"},
        allowed_event_types=["evolution.candidate.produced"],
        allowed_type_prefixes=[],
    )

    async def fake_authenticate_source(db, authorization):
        return source

    monkeypatch.setattr(api, "_authenticate_source", fake_authenticate_source)

    response = TestClient(_app(_Db())).post(
        "/webhooks/github/github-main",
        json={"action": "closed"},
        headers={
            "Authorization": "Bearer psk_good",
            "X-Hub-Signature-256": "sha256=bad",
            "X-GitHub-Event": "pull_request",
        },
    )

    assert response.status_code == 401
