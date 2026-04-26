from coordinator.main import (
    CoordinatorConfig,
    _build_agent_env,
    _build_agent_launch,
)


def test_build_agent_launch_uses_pod_scoped_volumes_and_runner_command() -> None:
    cfg = CoordinatorConfig(
        bundle_repo="git@example.com/bundle.git",
        workspace_repo="git@example.com/target.git",
        job_id="job-123",
        task_id="task-456",
        role="worker",
        goal="ship fix",
        pasloe_url="http://pasloe:8080",
        pod_id="yoitsu-abcd",
        pod_token="token-xyz",
        trenni_api_url="http://trenni:9090",
        bundle_vol_name="yoitsu-abcd-bundle-vol",
        target_vol_name="yoitsu-abcd-target-vol",
        comms_vol_name="yoitsu-abcd-comms-vol",
        job_timeout_seconds=120,
    )

    volumes, command = _build_agent_launch(cfg)

    assert volumes == [
        "yoitsu-abcd-bundle-vol:/volumes/bundle:ro",
        "yoitsu-abcd-target-vol:/volumes/target:rw",
        "yoitsu-abcd-comms-vol:/volumes/comms:rw",
    ]
    assert command[:6] == [
        "--bundle",
        "/volumes/bundle",
        "--role",
        "worker",
        "--goal",
        "ship fix",
    ]
    assert "--job-id" in command
    assert "--workspace" in command
    assert "--comms-socket" in command
    assert "--job-timeout" in command
    assert ["--pasloe-url", "http://pasloe:8080"] == command[-2:]


def test_build_agent_launch_omits_pasloe_flag_when_url_empty() -> None:
    cfg = CoordinatorConfig(
        bundle_repo="git@example.com/bundle.git",
        workspace_repo="git@example.com/target.git",
        job_id="job-123",
        goal="ship fix",
        pasloe_url="",
        pod_id="yoitsu-abcd",
        pod_token="token-xyz",
        trenni_api_url="http://trenni:9090",
        bundle_vol_name="yoitsu-abcd-bundle-vol",
        target_vol_name="yoitsu-abcd-target-vol",
        comms_vol_name="yoitsu-abcd-comms-vol",
    )

    _, command = _build_agent_launch(cfg)
    assert "--pasloe-url" not in command


def test_build_agent_env_passes_shared_pasloe_source_key(monkeypatch) -> None:
    monkeypatch.setenv("PASLOE_PUSH_KEY", "psk_internal")
    monkeypatch.setenv("PASLOE_SOURCE_ID", "yoitsu-internal")
    monkeypatch.setenv("PASLOE_PUSH_KEY_RUNNER", "psk_legacy_runner")

    cfg = CoordinatorConfig(
        bundle_repo="git@example.com/bundle.git",
        workspace_repo="git@example.com/target.git",
        job_id="job-123",
        task_id="task-456",
        role="worker",
        goal="ship fix",
        pasloe_url="http://pasloe:8080",
        pod_id="yoitsu-abcd",
        pod_token="token-xyz",
        trenni_api_url="http://trenni:9090",
        bundle_vol_name="yoitsu-abcd-bundle-vol",
        target_vol_name="yoitsu-abcd-target-vol",
        comms_vol_name="yoitsu-abcd-comms-vol",
    )

    env = _build_agent_env(cfg, "bundle-sha")

    assert env["PASLOE_PUSH_KEY"] == "psk_internal"
    assert env["PASLOE_SOURCE_ID"] == "yoitsu-internal"
    assert env["PASLOE_PUSH_KEY_RUNNER"] == "psk_legacy_runner"


def test_coordinator_config_reads_pod_env_vars(monkeypatch) -> None:
    """CoordinatorConfig should read POD_* env vars via validation_alias."""
    monkeypatch.setenv("POD_ID", "pod-from-env")
    monkeypatch.setenv("POD_TOKEN", "token-from-env")
    monkeypatch.setenv("POD_TRENNI_URL", "http://trenni-env:9090")
    monkeypatch.setenv("POD_BUNDLE_VOL", "bundle-vol-from-env")
    monkeypatch.setenv("POD_TARGET_VOL", "target-vol-from-env")
    monkeypatch.setenv("POD_COMMS_VOL", "comms-vol-from-env")

    cfg = CoordinatorConfig(
        bundle_repo="git@example.com/bundle.git",
        workspace_repo="git@example.com/target.git",
        job_id="job-123",
    )

    assert cfg.pod_id == "pod-from-env"
    assert cfg.pod_token == "token-from-env"
    assert cfg.trenni_api_url == "http://trenni-env:9090"
    # Volume names are read from POD_*_VOL
    assert cfg.bundle_vol_name == "bundle-vol-from-env"
    assert cfg.target_vol_name == "target-vol-from-env"
    assert cfg.comms_vol_name == "comms-vol-from-env"
    # Container paths are fixed, not from env
    assert cfg.bundle_volume == "/volumes/bundle"
    assert cfg.target_volume == "/volumes/target"
    assert cfg.comms_volume == "/volumes/comms"


def test_coordinator_config_validate_pod_env_missing_vars() -> None:
    """validate_pod_env should raise if POD_* vars are missing."""
    cfg = CoordinatorConfig(
        bundle_repo="git@example.com/bundle.git",
        workspace_repo="git@example.com/target.git",
        job_id="job-123",
        pod_id="",  # Missing
        pod_token="token-ok",
        trenni_api_url="http://trenni:9090",
        bundle_vol_name="bundle-ok",
        target_vol_name="",  # Missing
        comms_vol_name="comms-ok",
    )

    try:
        cfg.validate_pod_env()
        assert False, "Expected RuntimeError"
    except RuntimeError as exc:
        assert "POD_ID" in str(exc)
        assert "POD_TARGET_VOL" in str(exc)
        assert "POD_TOKEN" not in str(exc)  # Not missing
