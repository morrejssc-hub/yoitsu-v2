from __future__ import annotations

import os
from pathlib import Path
import shlex
import subprocess


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "deploy-quadlet.sh"
POSTGRES_QUADLET = REPO_ROOT / "deploy" / "quadlet" / "yoitsu-v2-postgres.container"


def _source_and_run(body: str, *, tmp_home: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(tmp_home)
    env["YOITSU_DEPLOY_SKIP_MAIN"] = "1"
    return subprocess.run(
        ["bash", "-lc", f"source {shlex.quote(str(SCRIPT))}\n{body}"],
        cwd=REPO_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def test_ensure_trenni_env_syncs_repo_env(tmp_path: Path) -> None:
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    (fake_repo / ".env").write_text(
        "\n".join(
            [
                "OPENAI_API_KEY=test-openai-key",
                "OPENAI_BASE_URL=https://llm.example/v1",
                "RUNNER_LLM_MODEL=qwen-test",
                "GIT_TOKEN=test-git-token",
                "S3_ENDPOINT=http://127.0.0.1:9000",
                "S3_ACCESS_KEY=test-access",
                "S3_SECRET_KEY=test-secret",
                "S3_BUCKET=yoitsu",
                "S3_REGION=us-east-1",
                "",
            ]
        )
    )

    app_config = tmp_path / "app-config"
    container_config = tmp_path / "container-config"
    legacy_config = tmp_path / "legacy-config"

    _source_and_run(
        "\n".join(
            [
                f"repo_root={shlex.quote(str(fake_repo))}",
                f"app_config_dir={shlex.quote(str(app_config))}",
                f"config_dir={shlex.quote(str(container_config))}",
                f"legacy_config_dir={shlex.quote(str(legacy_config))}",
                "ensure_trenni_env 9100",
                "sync_repo_env 9100",
            ]
        ),
        tmp_home=tmp_path,
    )

    trenni_env = (app_config / "trenni.env").read_text()
    assert "TRENNI_API_PORT=9100" in trenni_env
    assert "PASLOE_SOURCE_ID=yoitsu-internal" in trenni_env
    assert "TRENNI_RUNNER_LLM_MODEL=qwen-test" in trenni_env
    assert "TRENNI_RUNNER_LLM_BASE=https://llm.example/v1" in trenni_env
    assert "OPENAI_API_KEY=test-openai-key" in trenni_env
    assert "GIT_TOKEN=test-git-token" in trenni_env
    assert "S3_ENDPOINT=http://127.0.0.1:9000" in trenni_env
    assert "S3_ACCESS_KEY=test-access" in trenni_env
    assert "S3_SECRET_KEY=test-secret" in trenni_env
    assert "S3_BUCKET=yoitsu" in trenni_env
    assert "S3_REGION=us-east-1" in trenni_env

    repo_env = (fake_repo / ".env").read_text()
    assert "PASLOE_URL=http://127.0.0.1:8080" in repo_env
    assert "TRENNI_URL=http://127.0.0.1:9100" in repo_env
    assert "TRENNI_PASLOE_URL=http://127.0.0.1:8080" in repo_env


def test_pick_trenni_port_skips_unavailable_preferred(tmp_path: Path) -> None:
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    (fake_repo / ".env").write_text("TRENNI_API_PORT=8100\n")

    result = _source_and_run(
        "\n".join(
            [
                f"repo_root={shlex.quote(str(fake_repo))}",
                f"app_config_dir={shlex.quote(str(tmp_path / 'app-config'))}",
                "port_available() { [[ \"$1\" == \"9100\" ]]; }",
                "pick_trenni_port",
            ]
        ),
        tmp_home=tmp_path,
    )

    assert result.stdout.strip() == "9100"


def test_start_stack_starts_core_units(tmp_path: Path) -> None:
    calls = tmp_path / "systemctl.calls"

    _source_and_run(
        "\n".join(
            [
                f"calls={shlex.quote(str(calls))}",
                "systemctl() { printf '%s\\n' \"$*\" >> \"$calls\"; }",
                "start_stack",
            ]
        ),
        tmp_home=tmp_path,
    )

    call_log = calls.read_text()
    assert "--user start" in call_log
    assert "yoitsu-v2-pod.service" in call_log
    assert "yoitsu-v2-postgres.service" in call_log
    assert "yoitsu-v2-pasloe.service" in call_log
    assert "yoitsu-v2-ingress.service" in call_log


def test_start_trenni_service_starts_after_core_units(tmp_path: Path) -> None:
    calls = tmp_path / "systemctl.calls"

    _source_and_run(
        "\n".join(
            [
                f"calls={shlex.quote(str(calls))}",
                "systemctl() { printf '%s\\n' \"$*\" >> \"$calls\"; }",
                "start_stack",
                "start_trenni_service",
            ]
        ),
        tmp_home=tmp_path,
    )

    call_log = calls.read_text()
    assert call_log.index("yoitsu-v2-ingress.service") < call_log.index(
        "yoitsu-v2-trenni.service"
    )


def test_postgres_quadlet_uses_missing_pull_policy() -> None:
    text = POSTGRES_QUADLET.read_text()

    assert "Pull=missing" in text
    assert "Pull=newer" not in text
