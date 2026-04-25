from pathlib import Path
from types import SimpleNamespace

import pytest

from coordinator.main import CoordinatorConfig, _run_analyzer_with_timeout, _run_post_success


def test_run_analyzer_with_timeout_returns_result(tmp_path: Path) -> None:
    analyzer = tmp_path / "ok_analyzer.py"
    analyzer.write_text(
        "def analyze(*, events, job_id):\n"
        "    return {'job_id': job_id, 'event_count': len(events)}\n"
    )

    result = _run_analyzer_with_timeout(
        analyzer,
        job_id="job-1",
        events=[{"id": "evt-1"}],
        timeout_seconds=1.0,
    )

    assert result == {"job_id": "job-1", "event_count": 1}


def test_run_analyzer_with_timeout_hard_stops_long_running_analyzer(tmp_path: Path) -> None:
    analyzer = tmp_path / "slow_analyzer.py"
    analyzer.write_text(
        "import time\n\n"
        "def analyze(*, events, job_id):\n"
        "    time.sleep(5)\n"
        "    return {'job_id': job_id}\n"
    )

    with pytest.raises(TimeoutError):
        _run_analyzer_with_timeout(
            analyzer,
            job_id="job-1",
            events=[],
            timeout_seconds=0.2,
        )


def test_post_success_copies_audit_run_to_analyzer_result(tmp_path: Path) -> None:
    obs_dir = tmp_path / "observations"
    obs_dir.mkdir()
    (obs_dir / "sample.py").write_text(
        "def analyze(*, events, job_id):\n"
        "    return {'signal': 'ok'}\n",
        encoding="utf-8",
    )
    emitted: list[tuple[str, dict]] = []

    class Emitter:
        def emit(self, event_type: str, data: dict) -> None:
            emitted.append((event_type, data))

    cfg = CoordinatorConfig(
        bundle_repo="repo",
        workspace_repo="repo",
        job_id="job-1",
        task_env_ref={"audit_run": True},
    )
    bundle_yaml = SimpleNamespace(
        observation=SimpleNamespace(analyzers=[], accumulate=20, cooldown_minutes=30)
    )

    _run_post_success(cfg, tmp_path, bundle_yaml, "a" * 40, Emitter())

    assert emitted == [
        (
            "coordinator.analyzer.result",
            {
                "signal": "ok",
                "job_id": "job-1",
                "name": "sample",
                "bundle_sha": "a" * 40,
                "audit_run": True,
                "observation_config": {"accumulate": 20, "cooldown_minutes": 30},
            },
        )
    ]
