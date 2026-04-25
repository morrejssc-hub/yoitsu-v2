"""Tests for ControlPlane pause/resume lifecycle."""
from __future__ import annotations

from types import SimpleNamespace

from trenni.control_plane import ControlPlane


class _FakePasloe:
    def __init__(self) -> None:
        self.emitted: list[tuple[str, dict]] = []
        self.registered: list[dict] = []

    def append_event(self, event_type: str, *, data: dict) -> str:
        self.emitted.append((event_type, data))
        return "evt-fake"

    def poll_events(self, cursor=None, limit=100):
        return [], None

    def find_latest_event(self, type_: str):
        return None

    def register_source(self, **kwargs):
        self.registered.append(kwargs)
        return "psk_trenni"


class _FakeOrchestrator:
    def __init__(self) -> None:
        self.state = SimpleNamespace(tasks={}, jobs={}, cursor=None)
        self.launches: int = 0
        self._pending_emissions: list = []
        self._events_seen = 0
        self._pending_bundle_envs: set[str] = set()
        self.pasloe_push_keys: dict[str, str] = {}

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


def test_register_internal_pasloe_sources_rotates_and_exports_keys(monkeypatch):
    cp, pasloe, orch = _make_cp()
    created: list[tuple[str, dict]] = []

    class FakeClient:
        def __init__(self, base_url: str, source_id: str) -> None:
            self.source_id = source_id

        def register_source(self, **kwargs) -> str:
            created.append((self.source_id, kwargs))
            return f"psk_{self.source_id}"

        def close(self) -> None:
            pass

    monkeypatch.setattr("trenni.control_plane.PasloeClient", FakeClient)

    keys = cp._register_internal_pasloe_sources()

    assert keys == {
        "trenni": "psk_trenni",
        "coordinator": "psk_coordinator",
        "runner": "psk_runner",
    }
    assert orch.pasloe_push_keys == keys
    assert pasloe.registered[0]["allowed_type_prefixes"] == [
        "trenni.",
        "supervisor.",
        "orchestrator.",
    ]
    assert created == [
        ("coordinator", {"metadata": {"component": "coordinator"}, "allowed_type_prefixes": ["coordinator."]}),
        ("runner", {"metadata": {"component": "runner"}, "allowed_type_prefixes": ["agent."]}),
    ]
