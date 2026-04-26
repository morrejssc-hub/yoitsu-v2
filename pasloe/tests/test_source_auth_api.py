from __future__ import annotations

import hashlib
import hmac
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from pasloe import api


class _Db:
    async def commit(self) -> None:
        pass


class _Request:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.raw = json.dumps(payload).encode()

    async def body(self) -> bytes:
        return self.raw

    async def json(self) -> dict:
        return self.payload


@pytest.mark.anyio
async def test_register_source_requires_registration_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "_settings", lambda: SimpleNamespace(
        source_registration_key="reg",
        source_key_secret="secret",
    ))

    with pytest.raises(HTTPException) as exc:
        await api.post_source(api.RegisterSourceRequest(source_id="github"), _Db())

    assert exc.value.status_code == 401


@pytest.mark.anyio
async def test_register_source_returns_plaintext_key_but_stores_hash(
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

    response = await api.post_source(
        api.RegisterSourceRequest(
            source_id="github",
            metadata={"kind": "github_webhook"},
            allowed_event_types=["evolution.candidate.produced"],
        ),
        _Db(),
        authorization="Bearer reg",
    )

    push_key = response["push_key"]
    assert push_key.startswith("psk_")
    assert captured["source_id"] == "github"
    assert captured["push_key_hash"] != push_key
    assert captured["push_key_hash"].startswith("hmac-sha256:")


@pytest.mark.anyio
async def test_register_source_requires_source_key_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api, "_settings", lambda: SimpleNamespace(
        source_registration_key="reg",
        source_key_secret="",
    ))

    with pytest.raises(HTTPException) as exc:
        await api.post_source(
            api.RegisterSourceRequest(source_id="github"),
            _Db(),
            authorization="Bearer reg",
        )

    assert exc.value.status_code == 503


@pytest.mark.anyio
async def test_post_event_derives_source_from_push_key_and_ignores_body_source_id(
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

    response = await api.post_event(
        api.AppendRequest(type="trigger.manual.received", data={"goal": "x"}),
        _Db(),
        authorization="Bearer psk_good",
    )

    assert response.id == "evt-1"
    assert captured["source_id"] == "trusted-source"


@pytest.mark.anyio
async def test_post_event_rejects_disallowed_event_type(monkeypatch: pytest.MonkeyPatch) -> None:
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

    with pytest.raises(HTTPException) as exc:
        await api.post_event(
            api.AppendRequest(type="trigger.manual.received", data={}),
            _Db(),
            authorization="Bearer psk_good",
        )

    assert exc.value.status_code == 403


@pytest.mark.anyio
async def test_github_webhook_writes_evolution_candidate_without_ingress(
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
    request = _Request(payload)
    signature = "sha256=" + hmac.new(b"hook-secret", request.raw, hashlib.sha256).hexdigest()

    response = await api.post_github_webhook(
        "github-main",
        request,
        _Db(),
        authorization="Bearer psk_good",
        x_hub_signature_256=signature,
        x_github_event="pull_request",
        x_github_delivery="delivery-1",
    )

    assert response.id == "evt-candidate"
    assert captured["source_id"] == "github-main"
    assert captured["type"] == "evolution.candidate.produced"
    assert "parent_sha" not in captured["data"]
    assert captured["data"]["child_sha"] == "c" * 40
    assert captured["data"]["delivery_id"] == "delivery-1"


@pytest.mark.anyio
async def test_github_webhook_rejects_bad_signature(monkeypatch: pytest.MonkeyPatch) -> None:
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

    with pytest.raises(HTTPException) as exc:
        await api.post_github_webhook(
            "github-main",
            _Request({"action": "closed"}),
            _Db(),
            authorization="Bearer psk_good",
            x_hub_signature_256="sha256=bad",
            x_github_event="pull_request",
        )

    assert exc.value.status_code == 401
