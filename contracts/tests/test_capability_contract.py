"""Tests for the new capability contract (event-taxonomy.md §5.2)."""

from __future__ import annotations

from pathlib import Path

from yoitsu_contracts.capability import (
    CapabilityContext,
    CapabilityError,
    CapabilityProtocol,
    CapabilityResult,
    EventSpec,
    load_capabilities,
    run_capability_setup,
    run_capability_finalize,
)


# ===========================================================================
# CapabilityContext
# ===========================================================================

class TestCapabilityContext:
    def test_minimal(self, tmp_path):
        ctx = CapabilityContext(
            job_id="j1",
            trenni_url="http://localhost:8080",
            pod_token="tok",
            bundle_path=tmp_path,
            workspace_path=tmp_path,
            role="worker",
        )
        assert ctx.job_id == "j1"
        assert ctx.task_id == ""
        assert ctx.goal == ""
        assert ctx.bundle_repo == ""

    def test_full(self, tmp_path):
        ctx = CapabilityContext(
            job_id="j1",
            trenni_url="http://localhost:8080",
            pod_token="tok",
            bundle_path=tmp_path,
            workspace_path=tmp_path,
            role="worker",
            task_id="t1",
            goal="do work",
            bundle_repo="https://bundle.git",
            workspace_repo="https://target.git",
            bundle_sha="abc123",
            task_env_ref={"scenario": "freeplay"},
        )
        assert ctx.task_id == "t1"
        assert ctx.bundle_sha == "abc123"
        assert ctx.task_env_ref == {"scenario": "freeplay"}


# ===========================================================================
# CapabilityResult & EventSpec
# ===========================================================================

class TestCapabilityResult:
    def test_success_no_events(self):
        r = CapabilityResult(ok=True)
        assert r.ok
        assert r.events == []
        assert r.error is None

    def test_success_with_events(self):
        r = CapabilityResult(
            ok=True,
            events=[EventSpec(type="coordinator.capability.completed", data={"job_id": "j1"})],
        )
        assert len(r.events) == 1

    def test_failure(self):
        r = CapabilityResult(ok=False, error="git push failed")
        assert not r.ok
        assert r.error == "git push failed"


class TestEventSpec:
    def test_minimal(self):
        e = EventSpec(type="coordinator.capability.completed")
        assert e.type == "coordinator.capability.completed"
        assert e.data == {}

    def test_with_data(self):
        e = EventSpec(type="coordinator.capability.failed", data={"error": "boom"})
        assert e.data["error"] == "boom"


# ===========================================================================
# load_capabilities
# ===========================================================================

class TestLoadCapabilities:
    def test_load_valid_capability(self, tmp_path):
        cap_dir = tmp_path / "capabilities"
        cap_dir.mkdir()
        (cap_dir / "dummy.py").write_text(
            "def setup(ctx): return CapabilityResult(ok=True)\n"
            "def finalize(ctx): return CapabilityResult(ok=True)\n"
            "from yoitsu_contracts.capability import CapabilityResult\n"
        )
        caps = load_capabilities(tmp_path, ["dummy"])
        assert len(caps) == 1
        assert hasattr(caps[0], "setup")
        assert hasattr(caps[0], "finalize")

    def test_missing_capability_raises(self, tmp_path):
        (tmp_path / "capabilities").mkdir()
        try:
            load_capabilities(tmp_path, ["nonexistent"])
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("Should have raised FileNotFoundError")

    def test_capability_without_setup_raises(self, tmp_path):
        cap_dir = tmp_path / "capabilities"
        cap_dir.mkdir()
        (cap_dir / "broken.py").write_text(
            "def finalize(ctx): pass\n"
        )
        try:
            load_capabilities(tmp_path, ["broken"])
        except AttributeError:
            pass
        else:
            raise AssertionError("Should have raised AttributeError")


# ===========================================================================
# run_capability_setup / finalize
# ===========================================================================

class _FakeCap:
    """A minimal capability module for testing."""
    __name__ = "_cap_fake"

    def __init__(self, setup_ok=True, finalize_ok=True, setup_events=None, finalize_events=None, setup_error=None, finalize_error=None):
        self._setup_ok = setup_ok
        self._finalize_ok = finalize_ok
        self._setup_events = setup_events or []
        self._finalize_events = finalize_events or []
        self._setup_error = setup_error
        self._finalize_error = finalize_error

    def setup(self, ctx):
        return CapabilityResult(ok=self._setup_ok, events=self._setup_events, error=self._setup_error)

    def finalize(self, ctx):
        return CapabilityResult(ok=self._finalize_ok, events=self._finalize_events, error=self._finalize_error)


class TestRunCapabilitySetup:
    def test_success_returns_events(self):
        cap = _FakeCap(setup_events=[
            EventSpec(type="coordinator.capability.completed", data={"job_id": "j1", "name": "fake"}),
        ])
        ctx = CapabilityContext(
            job_id="j1", trenni_url="http://x", pod_token="t",
            bundle_path=Path("/tmp"), workspace_path=Path("/tmp"), role="worker",
        )
        events = run_capability_setup([cap], ctx)
        assert len(events) == 1
        assert events[0].type == "coordinator.capability.completed"

    def test_failure_raises_capability_error(self):
        cap = _FakeCap(setup_ok=False, setup_error="fail", setup_events=[
            EventSpec(type="coordinator.capability.failed", data={"error": "fail"}),
        ])
        ctx = CapabilityContext(
            job_id="j1", trenni_url="http://x", pod_token="t",
            bundle_path=Path("/tmp"), workspace_path=Path("/tmp"), role="worker",
        )
        try:
            run_capability_setup([cap], ctx)
        except CapabilityError as exc:
            assert exc.error == "fail"
            assert len(exc.events) >= 1  # capability events + runner-added capability.failed
        else:
            raise AssertionError("Should have raised CapabilityError")

    def test_non_canonical_event_type_is_rejected(self):
        """Bundles must not emit legacy event types like capability.git.cloned."""
        cap = _FakeCap(setup_events=[
            EventSpec(type="capability.git.cloned", data={"job_id": "j1"}),
        ])
        ctx = CapabilityContext(
            job_id="j1", trenni_url="http://x", pod_token="t",
            bundle_path=Path("/tmp"), workspace_path=Path("/tmp"), role="worker",
        )
        try:
            run_capability_setup([cap], ctx)
        except CapabilityError as exc:
            assert "non_canonical_event_type" in exc.events[-1].data["error"]
            assert exc.events[-1].type == "coordinator.capability.failed"
        else:
            raise AssertionError("Should have raised CapabilityError")


class TestRunCapabilityFinalize:
    def test_success_returns_events(self):
        cap = _FakeCap(finalize_events=[
            EventSpec(type="coordinator.capability.completed", data={"job_id": "j1"}),
        ])
        ctx = CapabilityContext(
            job_id="j1", trenni_url="http://x", pod_token="t",
            bundle_path=Path("/tmp"), workspace_path=Path("/tmp"), role="worker",
        )
        events = run_capability_finalize([cap], ctx)
        assert len(events) == 1
