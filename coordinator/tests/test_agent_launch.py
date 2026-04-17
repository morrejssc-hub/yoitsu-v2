from coordinator.main import (
    CoordinatorConfig,
    _build_agent_launch,
    _resolve_pod_id,
    _resolve_trenni_api_url,
)


def test_build_agent_launch_uses_pod_scoped_volumes_and_runner_command() -> None:
    cfg = CoordinatorConfig(
        bundle_repo="git@example.com/bundle.git",
        target_repo="git@example.com/target.git",
        job_id="job-123",
        task_id="task-456",
        role="worker",
        goal="ship fix",
        pasloe_url="http://pasloe:8080",
        pod_id="yoitsu-abcd",
        job_timeout_seconds=120,
    )

    volumes, command = _build_agent_launch(cfg)

    assert volumes == [
        "yoitsu-abcd-bundle-vol:/volumes/bundle:ro",
        "yoitsu-abcd-target-vol:/volumes/target:rw",
        "yoitsu-abcd-comms-vol:/volumes/comms:rw",
    ]
    assert command[:10] == [
        "python",
        "-m",
        "runner",
        "--bundle",
        "/volumes/bundle",
        "--role",
        "worker",
        "--goal",
        "ship fix",
        "--job-id",
    ]
    assert "--target" in command
    assert "--comms-socket" in command
    assert "--job-timeout" in command
    assert ["--pasloe-url", "http://pasloe:8080"] == command[-2:]


def test_build_agent_launch_omits_pasloe_flag_when_url_empty() -> None:
    cfg = CoordinatorConfig(
        bundle_repo="git@example.com/bundle.git",
        target_repo="git@example.com/target.git",
        job_id="job-123",
        goal="ship fix",
        pasloe_url="",
        pod_id="yoitsu-abcd",
    )

    _, command = _build_agent_launch(cfg)
    assert "--pasloe-url" not in command


def test_resolve_trenni_api_url_uses_default_when_empty() -> None:
    cfg = CoordinatorConfig(
        bundle_repo="git@example.com/bundle.git",
        target_repo="git@example.com/target.git",
        job_id="job-123",
        goal="ship fix",
        trenni_api_url="",
        pod_id="yoitsu-abcd",
    )
    assert _resolve_trenni_api_url(cfg) == "http://127.0.0.1:9090"


def test_resolve_pod_id_from_hostname(monkeypatch) -> None:
    cfg = CoordinatorConfig(
        bundle_repo="git@example.com/bundle.git",
        target_repo="git@example.com/target.git",
        job_id="job-123",
        goal="ship fix",
        pod_id="",
    )
    monkeypatch.setenv("POD_ID", "")
    monkeypatch.setenv("HOSTNAME", "yoitsu-abcdef12-coordinator")
    assert _resolve_pod_id(cfg) == "yoitsu-abcdef12"
