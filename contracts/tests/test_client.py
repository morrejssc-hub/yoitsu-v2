from __future__ import annotations

from yoitsu_contracts.client import PasloeClient


def test_shared_pasloe_push_key_uses_internal_source(monkeypatch):
    monkeypatch.setenv("PASLOE_PUSH_KEY_COORDINATOR", "psk_old_coord")
    monkeypatch.setenv("PASLOE_PUSH_KEY", "psk_internal")

    client = PasloeClient("", source_id="coordinator")

    assert client._source_id == "yoitsu-internal"
    assert client._push_key == "psk_internal"


def test_shared_pasloe_push_key_accepts_explicit_source_id(monkeypatch):
    monkeypatch.setenv("PASLOE_PUSH_KEY", "psk_internal")
    monkeypatch.setenv("PASLOE_SOURCE_ID", "custom-internal")

    client = PasloeClient("", source_id="coordinator")

    assert client._source_id == "custom-internal"
    assert client._push_key == "psk_internal"


def test_legacy_pasloe_push_key_keeps_component_source(monkeypatch):
    monkeypatch.delenv("PASLOE_PUSH_KEY", raising=False)
    monkeypatch.setenv("PASLOE_PUSH_KEY_COORDINATOR", "psk_coord")

    client = PasloeClient("", source_id="coordinator")

    assert client._source_id == "coordinator"
    assert client._push_key == "psk_coord"
