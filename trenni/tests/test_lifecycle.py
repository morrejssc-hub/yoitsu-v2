"""Tests for ControlPlane pause/resume lifecycle."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from yoitsu_contracts.events import EventTypes
from trenni.control_plane import ControlPlane


class _FakePasloe:
    def __init__(self) -> None:
        self.emitted: list[tuple[str, dict]] = []
        self.poll_calls: list[dict] = []
        self.latest_checkpoint: dict | None = None
        self.fail_on: set[str] = set()

    def append_event(self, event_type: str, *, data: dict) -> str:
        if event_type in self.fail_on:
            raise RuntimeError(f"append failed: {event_type}")
        self.emitted.append((event_type, data))
        return f"evt-{len(self.emitted)}"

    def poll_events(self, cursor=None, limit=100):
        self.poll_calls.append({"cursor": cursor, "limit": limit})
        return [], None

    def find_latest_event(self, type_: str):
        if type_ == EventTypes.TRENNI_CHECKPOINT_WRITTEN:
            return self.latest_checkpoint
        for index, (event_type, data) in reversed(list(enumerate(self.emitted, start=1))):
            if event_type == type_:
                return {
                    "id": f"evt-{index}",
                    "type": event_type,
                    "source_id": "trenni",
                    "ts": f"2026-04-25T00:00:{index:02d}+00:00",
                    "data": data,
                }
        return None


class _FakeOrchestrator:
    def __init__(self) -> None:
        self.state = SimpleNamespace(tasks={}, jobs={}, cursor=None)
        self.launches: int = 0
        self._pending_emissions: list = []
        self._events_seen = 0
        self._pending_bundle_envs: set[str] = set()
        self.pasloe_push_keys: dict[str, str] = {}
        self.deserialized: list[dict] = []

    def replay(self, events): pass
    def process_events(self, events): pass
    def emit_pending_task_creations(self): pass
    def emit_pending_task_terminals(self): pass
    def emit_pending_task_pending(self): pass
    def drain_emissions(self): return []
    def _requeue_emissions(self, batch): pass
    def pending_backfill_jobs(self, now, window): return []
    def scan_stalled_tasks(self, now, timeout): return []
    def pending_bundle_envs(self) -> set[str]: return self._pending_bundle_envs.copy()
    def mark_bundle_env_loaded(self, bundle_url: str) -> None: self._pending_bundle_envs.discard(bundle_url)
    def register_bundle_env(self, bundle_url: str, task_environment: dict) -> None: pass
    def configure_pasloe_push_keys(self, keys: dict[str, str]) -> None: self.pasloe_push_keys = dict(keys)
    def split_bundle_env_key(self, key: str) -> tuple[str, str]: return key, ""
    def serialize_state(self) -> dict: return {"cursor": self.state.cursor}
    def deserialize_state(self, data: dict) -> None:
        self.deserialized.append(dict(data))
        self.state.cursor = data.get("cursor")

    def launch_ready_jobs(self):
        self.launches += 1


def _make_cp() -> tuple[ControlPlane, _FakePasloe, _FakeOrchestrator]:
    settings = SimpleNamespace(
        pasloe_url="http://fake",
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
        checkpoint_enabled=False,
        checkpoint_interval_seconds=300.0,
        watchdog_check_interval_seconds=60.0,
        watchdog_timeout_seconds=3600.0,
    )
    orch = _FakeOrchestrator()
    cp = ControlPlane.__new__(ControlPlane)
    import threading
    cp._settings = settings
    cp._pasloe = _FakePasloe()
    cp._tm = orch
    cp._last_checkpoint_ts = 0.0
    cp._last_watchdog_ts = 0.0
    cp._paused = threading.Event()
    cp._startup_cursor = None
    return cp, cp._pasloe, orch


def test_initially_running():
    cp, _, _ = _make_cp()
    assert not cp.is_paused


def test_pause_stops_launches():
    cp, pasloe, orch = _make_cp()
    cp.pause(reason="test")
    assert cp.is_paused
    cp._tick()
    assert orch.launches == 0
    emitted_types = [t for t, _ in pasloe.emitted]
    assert "trenni.control_plane.paused" in emitted_types


def test_resume_restores_launches():
    cp, pasloe, orch = _make_cp()
    cp.pause(reason="test")
    cp.resume(reason="test")
    assert not cp.is_paused
    cp._tick()
    assert orch.launches == 1
    emitted_types = [t for t, _ in pasloe.emitted]
    assert "trenni.control_plane.resumed" in emitted_types


def test_double_pause_idempotent():
    cp, pasloe, _ = _make_cp()
    cp.pause()
    cp.pause()
    assert sum(1 for t, _ in pasloe.emitted if t == "trenni.control_plane.paused") == 1


def test_double_resume_idempotent():
    cp, pasloe, _ = _make_cp()
    cp.pause()
    cp.resume()
    cp.resume()
    assert sum(1 for t, _ in pasloe.emitted if t == "trenni.control_plane.resumed") == 1


def test_startup_requires_internal_pasloe_push_keys(monkeypatch):
    cp, pasloe, orch = _make_cp()
    monkeypatch.delenv("PASLOE_PUSH_KEY_TRENNI", raising=False)
    monkeypatch.delenv("PASLOE_PUSH_KEY_COORDINATOR", raising=False)
    monkeypatch.delenv("PASLOE_PUSH_KEY_RUNNER", raising=False)
    monkeypatch.delenv("PASLOE_PUSH_KEY", raising=False)

    with pytest.raises(RuntimeError, match="PASLOE_PUSH_KEY"):
        cp._startup()

    assert pasloe.emitted == []
    assert orch.pasloe_push_keys == {}


def test_startup_accepts_shared_internal_pasloe_push_key(monkeypatch):
    cp, pasloe, orch = _make_cp()
    monkeypatch.delenv("PASLOE_PUSH_KEY_TRENNI", raising=False)
    monkeypatch.delenv("PASLOE_PUSH_KEY_COORDINATOR", raising=False)
    monkeypatch.delenv("PASLOE_PUSH_KEY_RUNNER", raising=False)
    monkeypatch.setenv("PASLOE_PUSH_KEY", "psk_internal")

    cp._startup()

    assert orch.pasloe_push_keys == {
        "trenni": "psk_internal",
        "coordinator": "psk_internal",
        "runner": "psk_internal",
    }
    assert any(t == "trenni.control_plane.inited" for t, _ in pasloe.emitted)


def test_startup_shared_pasloe_push_key_overrides_legacy_keys(monkeypatch):
    cp, pasloe, orch = _make_cp()
    monkeypatch.setenv("PASLOE_PUSH_KEY_TRENNI", "psk_old_trenni")
    monkeypatch.setenv("PASLOE_PUSH_KEY_COORDINATOR", "psk_old_coord")
    monkeypatch.setenv("PASLOE_PUSH_KEY_RUNNER", "psk_old_runner")
    monkeypatch.setenv("PASLOE_PUSH_KEY", "psk_internal")

    cp._startup()

    assert orch.pasloe_push_keys == {
        "trenni": "psk_internal",
        "coordinator": "psk_internal",
        "runner": "psk_internal",
    }
    assert any(t == "trenni.control_plane.inited" for t, _ in pasloe.emitted)


def test_startup_without_checkpoint_starts_fresh_and_checkpoints_before_inited(monkeypatch):
    cp, pasloe, orch = _make_cp()
    monkeypatch.setenv("PASLOE_PUSH_KEY_TRENNI", "psk_trenni")
    monkeypatch.setenv("PASLOE_PUSH_KEY_COORDINATOR", "psk_coord")
    monkeypatch.setenv("PASLOE_PUSH_KEY_RUNNER", "psk_runner")

    cp._startup()

    assert orch.pasloe_push_keys == {
        "trenni": "psk_trenni",
        "coordinator": "psk_coord",
        "runner": "psk_runner",
    }
    assert pasloe.poll_calls == []
    assert orch.deserialized == [{}]
    assert [event_type for event_type, _ in pasloe.emitted] == [
        EventTypes.TRENNI_CONTROL_PLANE_STARTED,
        EventTypes.TRENNI_CHECKPOINT_WRITTEN,
        EventTypes.TRENNI_CONTROL_PLANE_INITED,
    ]
    checkpoint = pasloe.emitted[1][1]
    assert checkpoint["cursor"] == "2026-04-25T00:00:01+00:00|evt-1"
    assert json.loads(checkpoint["state_json"]) == {
        "cursor": "2026-04-25T00:00:01+00:00|evt-1"
    }


def test_startup_started_failure_is_fatal(monkeypatch):
    cp, pasloe, _ = _make_cp()
    monkeypatch.setenv("PASLOE_PUSH_KEY_TRENNI", "psk_trenni")
    monkeypatch.setenv("PASLOE_PUSH_KEY_COORDINATOR", "psk_coord")
    monkeypatch.setenv("PASLOE_PUSH_KEY_RUNNER", "psk_runner")
    pasloe.fail_on.add(EventTypes.TRENNI_CONTROL_PLANE_STARTED)

    with pytest.raises(RuntimeError, match="append failed"):
        cp._startup()

    assert pasloe.emitted == []


def test_startup_checkpoint_failure_prevents_inited(monkeypatch):
    cp, pasloe, _ = _make_cp()
    monkeypatch.setenv("PASLOE_PUSH_KEY_TRENNI", "psk_trenni")
    monkeypatch.setenv("PASLOE_PUSH_KEY_COORDINATOR", "psk_coord")
    monkeypatch.setenv("PASLOE_PUSH_KEY_RUNNER", "psk_runner")
    pasloe.fail_on.add(EventTypes.TRENNI_CHECKPOINT_WRITTEN)

    with pytest.raises(RuntimeError, match="append failed"):
        cp._startup()

    assert [event_type for event_type, _ in pasloe.emitted] == [
        EventTypes.TRENNI_CONTROL_PLANE_STARTED,
    ]


def test_startup_with_checkpoint_replays_from_checkpoint_cursor(monkeypatch):
    cp, pasloe, orch = _make_cp()
    monkeypatch.setenv("PASLOE_PUSH_KEY_TRENNI", "psk_trenni")
    monkeypatch.setenv("PASLOE_PUSH_KEY_COORDINATOR", "psk_coord")
    monkeypatch.setenv("PASLOE_PUSH_KEY_RUNNER", "psk_runner")
    pasloe.latest_checkpoint = {
        "type": EventTypes.TRENNI_CHECKPOINT_WRITTEN,
        "data": {
            "cursor": "2026-04-24T01:00:00+00:00|old",
            "events_seen": 10,
            "state_json": json.dumps({"cursor": "2026-04-24T01:00:00+00:00|old"}),
        },
    }

    cp._startup()

    assert orch.deserialized == [{"cursor": "2026-04-24T01:00:00+00:00|old"}]
    assert pasloe.poll_calls == [
        {"cursor": "2026-04-24T01:00:00+00:00|old", "limit": 500}
    ]
    assert [event_type for event_type, _ in pasloe.emitted] == [
        EventTypes.TRENNI_CONTROL_PLANE_STARTED,
        EventTypes.TRENNI_CHECKPOINT_WRITTEN,
        EventTypes.TRENNI_CONTROL_PLANE_INITED,
    ]


def test_checkpoint_without_payload_cursor_uses_checkpoint_event_cursor(monkeypatch):
    cp, pasloe, orch = _make_cp()
    monkeypatch.setenv("PASLOE_PUSH_KEY_TRENNI", "psk_trenni")
    monkeypatch.setenv("PASLOE_PUSH_KEY_COORDINATOR", "psk_coord")
    monkeypatch.setenv("PASLOE_PUSH_KEY_RUNNER", "psk_runner")
    pasloe.latest_checkpoint = {
        "id": "ckpt-1",
        "type": EventTypes.TRENNI_CHECKPOINT_WRITTEN,
        "ts": "2026-04-24T02:00:00+00:00",
        "data": {
            "cursor": None,
            "events_seen": 0,
            "state_json": json.dumps({"cursor": None}),
        },
    }

    cp._startup()

    assert orch.deserialized == [{"cursor": None}]
    assert pasloe.poll_calls == [
        {"cursor": "2026-04-24T02:00:00+00:00|ckpt-1", "limit": 500}
    ]
