from __future__ import annotations

from types import SimpleNamespace

import pytest

from pasloe import bootstrap


@pytest.mark.anyio
async def test_seed_bootstrap_source_uses_fixed_push_key(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    settings = SimpleNamespace(
        bootstrap_push_key="psk_internal",
        bootstrap_source_id="yoitsu-internal",
        source_key_secret="secret",
    )

    async def fake_upsert_source(db, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(bootstrap, "upsert_source", fake_upsert_source)

    changed = await bootstrap.seed_bootstrap_source(object(), settings=settings)

    assert changed is True
    assert captured["source_id"] == "yoitsu-internal"
    assert captured["push_key_hash"].startswith("hmac-sha256:")
    assert captured["push_key_hash"] != "psk_internal"
    assert "coordinator." in captured["allowed_type_prefixes"]
    assert "trigger." in captured["allowed_type_prefixes"]
    assert captured["metadata"] == {"kind": "yoitsu_internal", "bootstrap": True}


@pytest.mark.anyio
async def test_seed_bootstrap_source_skips_when_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_upsert_source(db, **kwargs):
        raise AssertionError("upsert_source should not be called")

    monkeypatch.setattr(bootstrap, "upsert_source", fail_upsert_source)

    changed = await bootstrap.seed_bootstrap_source(
        object(),
        settings=SimpleNamespace(
            bootstrap_push_key="",
            bootstrap_source_id="yoitsu-internal",
            source_key_secret="secret",
        ),
    )

    assert changed is False
