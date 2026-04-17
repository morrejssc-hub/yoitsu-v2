from pathlib import Path

import pytest

from coordinator.main import _run_analyzer_with_timeout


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
