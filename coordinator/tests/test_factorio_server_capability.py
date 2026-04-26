from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from yoitsu_contracts.capability import CapabilityContext
from yoitsu_contracts.artifacts import load_artifacts_yaml


def _load_factorio_server():
    path = Path(__file__).resolve().parents[2] / "factorio-bundle" / "capabilities" / "factorio_server.py"
    spec = importlib.util.spec_from_file_location("factorio_server_under_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ctx(tmp_path: Path, task_env_ref: dict | None = None) -> CapabilityContext:
    bundle = tmp_path / "bundle"
    workspace = tmp_path / "workspace"
    bundle.mkdir()
    workspace.mkdir()
    return CapabilityContext(
        job_id="job-123",
        task_id="task-456",
        trenni_url="http://trenni.test",
        pod_token="token",
        bundle_path=bundle,
        workspace_path=workspace,
        role="worker",
        task_env_ref=task_env_ref,
    )


def test_stage_initial_save_from_file_ref(monkeypatch, tmp_path: Path) -> None:
    mod = _load_factorio_server()
    saves = tmp_path / "saves"
    monkeypatch.setattr(mod, "FACTORIO_SAVES_PATH", saves)
    source = tmp_path / "source.zip"
    source.write_bytes(b"save-bytes")
    digest = "sha256:" + hashlib.sha256(b"save-bytes").hexdigest()

    staged = mod._stage_initial_save(_ctx(
        tmp_path,
        {
            "save_ref": {
                "uri": f"file://{source}",
                "digest": digest,
                "size": len(b"save-bytes"),
            }
        },
    ))

    assert staged == saves / "source.zip"
    assert staged.read_bytes() == b"save-bytes"


def test_write_final_save_ref_records_artifact(monkeypatch, tmp_path: Path) -> None:
    mod = _load_factorio_server()
    artifacts = tmp_path / "artifacts"
    final_save = tmp_path / "latest.zip"
    final_save.write_bytes(b"final-save")
    monkeypatch.setattr(mod, "ARTIFACTS_PATH", artifacts)
    monkeypatch.setattr(mod, "_latest_save_mtime", lambda: 0.0)
    monkeypatch.setattr(mod, "_rcon_call", lambda command, timeout=15.0: "saved")
    monkeypatch.setattr(mod, "_wait_for_latest_save", lambda after_mtime: final_save)
    monkeypatch.setenv("S3_ENDPOINT", "https://s3.test")
    monkeypatch.setenv("S3_BUCKET", "yoitsu")
    ctx = _ctx(tmp_path)

    ref = mod._write_final_save_ref(ctx)

    digest = "sha256:" + hashlib.sha256(b"final-save").hexdigest()
    assert ref == {
        "uri": "s3://yoitsu/factorio/final-saves/task-456/job-123.zip",
        "digest": digest,
        "size": len(b"final-save"),
    }
    artifact_path = artifacts / "factorio-final-save-job-123.zip"
    assert artifact_path.read_bytes() == b"final-save"
    manifest = load_artifacts_yaml(ctx.bundle_path / "artifacts.yaml")
    entry = manifest.artifacts["factorio-final-save-job-123.zip"]
    assert entry.s3_uri == ref["uri"]
    assert entry.content_hash == digest


def test_lua_console_command_compacts_multiline_script() -> None:
    mod = _load_factorio_server()

    command = mod._lua_console_command("""
        local value = 1
        rcon.print(
          value
        )
    """)

    assert command.startswith("/c assert(load(")
    assert command.endswith("))()")
    assert "\\n" in command
    assert "rcon.print" in command
    assert "\n" not in command


def test_write_server_settings_disables_public_auth(monkeypatch, tmp_path: Path) -> None:
    mod = _load_factorio_server()
    data_path = tmp_path / "factorio"
    (data_path / "config").mkdir(parents=True)
    monkeypatch.setattr(mod, "FACTORIO_DATA_PATH", data_path)

    mod._write_server_settings()

    settings = json.loads((data_path / "config" / "server-settings.json").read_text())
    assert settings["visibility"] == {"public": False, "lan": False}
    assert settings["require_user_verification"] is False
    assert settings["username"] == ""
    assert settings["password"] == ""
    assert settings["token"] == ""
    assert settings["auto_pause"] is False


def test_wait_for_latest_save_rejects_stale_save(monkeypatch, tmp_path: Path) -> None:
    mod = _load_factorio_server()
    saves = tmp_path / "saves"
    saves.mkdir()
    stale = saves / "bootstrap.zip"
    stale.write_bytes(b"old-save")
    after_mtime = stale.stat().st_mtime
    ticks = iter([0.0, 0.0, 2.0])
    monkeypatch.setattr(mod, "FACTORIO_SAVES_PATH", saves)
    monkeypatch.setattr(mod.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(mod.time, "sleep", lambda seconds: None)

    with pytest.raises(TimeoutError, match="No Factorio save newer"):
        mod._wait_for_latest_save(after_mtime=after_mtime, timeout=1.0)


def test_ensure_simulation_advances_unpauses_and_returns_later_tick(monkeypatch) -> None:
    mod = _load_factorio_server()
    commands: list[str] = []
    outputs = iter(["10\n", "313\n"])

    def rcon(command: str, timeout: float = 15.0) -> str:
        commands.append(command)
        if "rcon.print(game.tick)" in command:
            return next(outputs)
        return ""

    monkeypatch.setattr(mod, "_rcon_call", rcon)
    monkeypatch.setattr(mod.time, "sleep", lambda seconds: None)

    assert mod._ensure_simulation_advances() == 313
    assert commands == [
        "/silent-command game.tick_paused = false",
        "/silent-command rcon.print(game.tick)",
        "/silent-command rcon.print(game.tick)",
    ]


def test_ensure_simulation_advances_rejects_stalled_tick(monkeypatch) -> None:
    mod = _load_factorio_server()
    outputs = iter(["0\n", "0\n"])

    def rcon(command: str, timeout: float = 15.0) -> str:
        if "rcon.print(game.tick)" in command:
            return next(outputs)
        return ""

    monkeypatch.setattr(mod, "_rcon_call", rcon)
    monkeypatch.setattr(mod.time, "sleep", lambda seconds: None)

    with pytest.raises(TimeoutError, match="did not advance"):
        mod._ensure_simulation_advances()


def test_read_game_tick_requires_integer(monkeypatch) -> None:
    mod = _load_factorio_server()
    monkeypatch.setattr(mod, "_rcon_call", lambda command, timeout=15.0: "not-a-tick\n")

    with pytest.raises(ValueError, match="no integer"):
        mod._read_game_tick()


def test_finalize_stops_container_after_audit_failure(monkeypatch, tmp_path: Path) -> None:
    mod = _load_factorio_server()
    ctx = _ctx(tmp_path)
    ctx.role = "auditor"
    stopped: list[str] = []
    monkeypatch.setattr(mod, "_container_id", "factorio-container")
    monkeypatch.setattr(
        mod,
        "_run_audit_case",
        lambda ctx: (_ for _ in ()).throw(RuntimeError("acceptance failed")),
    )

    def stop_container(ctx):
        stopped.append(ctx.job_id)
        return mod.EventSpec(
            type="coordinator.capability.completed",
            data={"name": "factorio.container_stopped", "job_id": ctx.job_id},
        )

    monkeypatch.setattr(mod, "_stop_container", stop_container)

    result = mod.finalize(ctx)

    assert result.ok is False
    assert result.error == "acceptance failed"
    assert stopped == ["job-123"]
    assert mod._container_id is None
    assert [event.data["name"] for event in result.events] == [
        "factorio.finalize_failed",
        "factorio.container_stopped",
    ]
