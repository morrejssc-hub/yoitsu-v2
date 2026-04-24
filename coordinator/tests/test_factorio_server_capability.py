from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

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
