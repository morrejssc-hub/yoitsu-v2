from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from coordinator.main import PrepareResult, main
from coordinator.socket_server import AgentResult
from yoitsu_contracts.artifacts import ArtifactsYaml


class _FakeEmitter:
    def __init__(self, pasloe_url: str, source_id: str) -> None:
        self.pasloe_url = pasloe_url
        self.source_id = source_id
        self.emitted: list[tuple[str, dict]] = []
        self.closed = False

    def emit(self, event_type: str, data: dict) -> str:
        self.emitted.append((event_type, data))
        return "evt-1"

    def close(self) -> None:
        self.closed = True


@dataclass
class _Harness:
    emitter: _FakeEmitter
    prepare_result: PrepareResult


def _configure_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BUNDLE_REPO", "git@example.com/bundle.git")
    monkeypatch.setenv("TARGET_REPO", "git@example.com/target.git")
    monkeypatch.setenv("JOB_ID", "job-123")
    monkeypatch.setenv("TASK_ID", "task-456")
    monkeypatch.setenv("ROLE", "worker")
    monkeypatch.setenv("GOAL", "ship fix")
    monkeypatch.setenv("PASLOE_URL", "http://pasloe.test")
    monkeypatch.setenv("POD_ID", "pod-123")
    monkeypatch.setenv("POD_TOKEN", "token-123")
    monkeypatch.setenv("POD_TRENNI_URL", "http://trenni.test")
    monkeypatch.setenv("POD_BUNDLE_VOL", "pod-123-bundle-vol")
    monkeypatch.setenv("POD_TARGET_VOL", "pod-123-target-vol")
    monkeypatch.setenv("POD_COMMS_VOL", "pod-123-comms-vol")


def _install_success_harness(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> _Harness:
    _configure_env(monkeypatch, tmp_path)

    emitter = _FakeEmitter("", "")
    prepare_result = PrepareResult(
        bundle_sha="abc123def456",
        bundle_yaml=type("BundleYaml", (), {"name": "bundle", "observation": type("Obs", (), {"analyzers": []})()})(),
        caps=[],
        s3=None,
        old_artifacts=ArtifactsYaml(),
    )

    monkeypatch.setattr("coordinator.main.CoordinatorEmitter", lambda pasloe_url, source_id: emitter)
    monkeypatch.setattr("coordinator.main._cleanup_socket", lambda server, socket_path: None)
    monkeypatch.setattr(
        "coordinator.main._stage_prepare",
        lambda cfg, bundle_path, target_path, artifacts_path, emitter: prepare_result,
    )
    monkeypatch.setattr(
        "coordinator.main._stage_start_agent",
        lambda cfg, bundle_sha, socket_path: object(),
    )
    monkeypatch.setattr(
        "coordinator.main._stage_wait",
        lambda cfg, server, socket_path: AgentResult(
            success=True,
            job_id=cfg.job_id,
            git_ref="deadbeef",
            summary="done",
        ),
    )

    def finalize(
        cfg,
        result,
        prepare_result_arg,
        bundle_path,
        target_path,
        artifacts_path,
        emitter_arg,
    ) -> bool:
        emitter_arg.emit("coordinator.job.completed", {
            "job_id": cfg.job_id,
            "task_id": cfg.task_id,
            "bundle_sha": prepare_result_arg.bundle_sha,
            "summary": result.summary,
            "git_ref": result.git_ref,
            "published_refs": [],
        })
        return True

    monkeypatch.setattr("coordinator.main._stage_finalize", finalize)
    monkeypatch.setattr(
        "coordinator.main._run_post_success",
        lambda cfg, bundle_path, bundle_yaml, bundle_sha, emitter_arg: None,
    )

    return _Harness(emitter=emitter, prepare_result=prepare_result)


@pytest.mark.parametrize(
    ("stage_name", "patch_target"),
    [
        ("prepare", "coordinator.main._stage_prepare"),
        ("start", "coordinator.main._stage_start_agent"),
        ("wait", "coordinator.main._stage_wait"),
        ("finalize", "coordinator.main._stage_finalize"),
        ("post_success", "coordinator.main._run_post_success"),
    ],
)
def test_main_emits_runtime_job_failed_with_stage_for_stage_exceptions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    stage_name: str,
    patch_target: str,
) -> None:
    harness = _install_success_harness(monkeypatch, tmp_path)

    def boom(*args, **kwargs):
        raise RuntimeError(f"{stage_name} exploded")

    monkeypatch.setattr(patch_target, boom)

    with pytest.raises(SystemExit) as excinfo:
        main()

    assert excinfo.value.code == 1
    assert harness.emitter.closed is True
    assert harness.emitter.emitted[-1][0] == "coordinator.job.failed"
    assert harness.emitter.emitted[-1][1]["stage"] == stage_name
    assert harness.emitter.emitted[-1][1]["error"] == f"{stage_name} exploded"
    assert harness.emitter.emitted[-1][1]["job_id"] == "job-123"


def test_post_success_exception_currently_emits_failed_after_completed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    harness = _install_success_harness(monkeypatch, tmp_path)

    def fail_post_success(cfg, bundle_path, bundle_yaml, bundle_sha, emitter_arg) -> None:
        raise RuntimeError("post-success exploded")

    monkeypatch.setattr("coordinator.main._run_post_success", fail_post_success)

    with pytest.raises(SystemExit) as excinfo:
        main()

    assert excinfo.value.code == 1
    event_types = [et for et, _ in harness.emitter.emitted]
    # Stage events are now emitted per phase
    assert "coordinator.job.completed" in event_types
    assert "coordinator.job.failed" in event_types
    # job.completed comes before job.failed (post_success runs after finalize)
    assert event_types.index("coordinator.job.completed") < event_types.index("coordinator.job.failed")
    assert harness.emitter.emitted[-1][1]["stage"] == "post_success"


def test_stage_finalize_agent_failure_payload_includes_stage_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    emitted: list[tuple[str, dict]] = []

    class _Emitter:
        def emit(self, event_type: str, data: dict) -> str:
            emitted.append((event_type, data))
            return "evt-1"

    prepare_result = PrepareResult(
        bundle_sha="abc123def456",
        bundle_yaml=object(),
        caps=[],
        s3=None,
        old_artifacts=ArtifactsYaml(),
    )

    from coordinator.main import _stage_finalize

    monkeypatch.setattr("coordinator.main.git_push", lambda *args, **kwargs: None)

    success = _stage_finalize(
        cfg=type(
            "Cfg",
            (),
            {
                "job_id": "job-123",
                "task_id": "task-456",
                "bundle_repo": "git@example.com/bundle.git",
                "target_repo": "git@example.com/target.git",
            },
        )(),
        result=AgentResult(success=False, error="agent failed"),
        prepare_result=prepare_result,
        bundle_path=Path("/tmp/bundle"),
        target_path=Path("/tmp/target"),
        artifacts_path=Path("/tmp/bundle/artifacts.yaml"),
        emitter=_Emitter(),
    )

    assert success is False
    assert emitted == [
        (
            "coordinator.job.failed",
            {
                "job_id": "job-123",
                "task_id": "task-456",
                "bundle_sha": "abc123def456",
                "error": "agent failed",
                "stage": "finalize",
            },
        )
    ]


def test_main_fail_fast_when_pod_env_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing POD_* env vars should fail-fast at 'config' stage.

    Note: Since emitter is initialized after validate_pod_env(), no event
    can be emitted for config stage failures. The error is logged instead.
    """
    # Set minimal env - missing POD_* vars
    monkeypatch.setenv("BUNDLE_REPO", "git@example.com/bundle.git")
    monkeypatch.setenv("TARGET_REPO", "git@example.com/target.git")
    monkeypatch.setenv("JOB_ID", "job-456")
    monkeypatch.setenv("PASLOE_URL", "http://pasloe.test")
    # Missing: POD_ID, POD_TOKEN, POD_TRENNI_URL, POD_*_VOL

    # Patch emitter to capture events (won't be called since emitter not initialized)
    emitted: list[tuple[str, dict]] = []

    class _Emitter:
        def __init__(self, pasloe_url: str, source_id: str) -> None:
            self.pasloe_url = pasloe_url
            self.source_id = source_id
            self.closed = False

        def emit(self, event_type: str, data: dict) -> str:
            emitted.append((event_type, data))
            return "evt-1"

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr("coordinator.main.CoordinatorEmitter", _Emitter)

    with pytest.raises(SystemExit) as excinfo:
        main()

    assert excinfo.value.code == 1
    # No events emitted since emitter not initialized before validate_pod_env
    assert emitted == []
