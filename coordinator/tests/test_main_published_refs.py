from __future__ import annotations

from pathlib import Path

from coordinator.main import PrepareResult, _build_published_refs, _extract_pr_url, _stage_finalize
from coordinator.socket_server import AgentResult
from yoitsu_contracts.artifacts import ArtifactsYaml
from yoitsu_contracts.capability import EventSpec


class _Emitter:
    def __init__(self) -> None:
        self.emitted: list[tuple[str, dict]] = []

    def emit(self, event_type: str, data: dict) -> str:
        self.emitted.append((event_type, data))
        return "evt-1"


def test_build_published_refs_includes_pr_url() -> None:
    refs = _build_published_refs("bundle-sha", "commit-sha", pr_url="https://github.com/acme/widgets/pull/7")

    assert refs == [
        {"name": "bundle_sha", "uri": "git+bundle@bundle-sha"},
        {"name": "target_commit", "uri": "git+target@commit-sha"},
        {"name": "pull_request", "uri": "https://github.com/acme/widgets/pull/7"},
    ]


def test_extract_pr_url_reads_git_pr_opened_event() -> None:
    pr_url = _extract_pr_url([
        EventSpec(
            type="coordinator.capability.completed",
            data={
                "job_id": "job-123",
                "name": "git.pr_opened",
                "pr_url": "https://github.com/acme/widgets/pull/7",
                "pr_number": 7,
            },
        )
    ])

    assert pr_url == "https://github.com/acme/widgets/pull/7"


def test_stage_finalize_includes_pr_url_in_job_completion(monkeypatch) -> None:
    emitter = _Emitter()
    prepare_result = PrepareResult(
        bundle_sha="bundle-sha",
        bundle_yaml=object(),
        caps=[object()],
        s3=None,
        old_artifacts=ArtifactsYaml(),
    )

    monkeypatch.setattr(
        "coordinator.main.run_capability_finalize",
        lambda caps, ctx: [
            EventSpec(
                type="coordinator.capability.completed",
                data={
                    "job_id": ctx.job_id,
                    "name": "git",
                    "phase": "finalize",
                    "details": {"action": "pushed", "branch": f"job/{ctx.job_id}"},
                },
            ),
            EventSpec(
                type="coordinator.capability.completed",
                data={
                    "job_id": ctx.job_id,
                    "name": "git.pr_opened",
                    "phase": "finalize",
                    "pr_url": "https://github.com/acme/widgets/pull/7",
                    "pr_number": 7,
                },
            ),
        ],
    )

    success = _stage_finalize(
        cfg=type(
            "Cfg",
            (),
            {
                "job_id": "job-123",
                "task_id": "task-456",
                "goal": "ship fix",
                "role": "worker",
                "bundle_repo": "git@example.com/bundle.git",
                "workspace_repo": "git@example.com/target.git",
                "trenni_api_url": "http://trenni:9090",
                "pod_token": "secret-token",
            },
        )(),
        result=AgentResult(success=True, git_ref="commit-sha", summary="done"),
        prepare_result=prepare_result,
        bundle_path=Path("/tmp/bundle"),
        workspace_path=Path("/tmp/target"),
        artifacts_path=Path("/tmp/bundle/artifacts.yaml"),
        emitter=emitter,
    )

    assert success is True
    completed = [payload for event_type, payload in emitter.emitted if event_type == "coordinator.job.completed"]
    assert completed == [
        {
            "job_id": "job-123",
            "task_id": "task-456",
            "bundle_sha": "bundle-sha",
            "summary": "done",
            "git_ref": "commit-sha",
            "published_refs": [
                {"name": "bundle_sha", "uri": "git+bundle@bundle-sha"},
                {"name": "target_commit", "uri": "git+target@commit-sha"},
                {"name": "pull_request", "uri": "https://github.com/acme/widgets/pull/7"},
            ],
        }
    ]
