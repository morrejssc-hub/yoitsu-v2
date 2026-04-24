from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


def _load_run_audit():
    path = Path(__file__).resolve().parents[2] / "scripts" / "run_audit.py"
    spec = importlib.util.spec_from_file_location("run_audit_under_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parse_bundle_ref_uses_last_at() -> None:
    mod = _load_run_audit()

    assert mod.parse_bundle_ref("git@github.com:org/repo.git@abc123") == (
        "git@github.com:org/repo.git",
        "abc123",
    )


def test_parse_bundle_ref_rejects_missing_sha() -> None:
    mod = _load_run_audit()

    with pytest.raises(ValueError, match="<repo>@<sha>"):
        mod.parse_bundle_ref("https://github.com/org/repo.git")


def test_classify_run_result_requires_matching_bundle_and_save_ref() -> None:
    mod = _load_run_audit()
    save_ref = {"uri": "s3://yoitsu/save.zip", "digest": "sha256:abc", "size": 12}

    assert mod.classify_run_result(
        expected_bundle_ref="abc123",
        completed_bundle_sha="abc123",
        final_save_ref=save_ref,
        terminal_state="completed",
    ) == "ok"
    assert mod.classify_run_result(
        expected_bundle_ref="abc123",
        completed_bundle_sha="def456",
        final_save_ref=save_ref,
        terminal_state="completed",
    ) == "infra_invalid"
    assert mod.classify_run_result(
        expected_bundle_ref="abc123",
        completed_bundle_sha="abc123",
        final_save_ref=None,
        terminal_state="completed",
    ) == "infra_invalid"
    assert mod.classify_run_result(
        expected_bundle_ref="abc123",
        completed_bundle_sha="abc123",
        final_save_ref=save_ref,
        terminal_state="failed",
    ) == "catastrophic_fail"


def test_submit_task_omits_workspace_repo_noise() -> None:
    mod = _load_run_audit()

    class Client:
        def __init__(self) -> None:
            self.data = None

        def post_event(self, data):
            self.data = data

    client = Client()

    mod.submit_task(
        client,
        task_id="task-1",
        bundle_url="https://github.com/org/bundle.git",
        bundle_ref="abc123",
        role="worker",
        goal="run",
        task_env={"factorio_version": "1.1.110"},
    )

    assert "workspace_repo" not in client.data


def test_current_tree_sha_reads_audit_tree(monkeypatch, tmp_path: Path) -> None:
    mod = _load_run_audit()
    captured: dict[str, object] = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return type("Result", (), {"stdout": "tree-sha\n"})()

    monkeypatch.setattr(mod.subprocess, "run", fake_run)

    assert mod.current_tree_sha(tmp_path, "abc123") == "tree-sha"
    assert captured["cmd"] == ["git", "-C", str(tmp_path), "rev-parse", "abc123:audit"]


def test_main_skips_audit_phase_when_run_is_infra_invalid(monkeypatch, tmp_path: Path) -> None:
    mod = _load_run_audit()
    suite = tmp_path / "suite.yaml"
    suite.write_text(
        """
version: 0
cases:
  - id: bootstrap-base
    goal: run
    task_env_ref: {}
""",
        encoding="utf-8",
    )
    run_calls: list[str] = []

    monkeypatch.setattr(mod, "Pasloe", lambda url: object())
    monkeypatch.setattr(mod, "current_tree_sha", lambda path, ref: "audit-tree")

    def fake_run_phase(client, *, label, **kwargs):
        run_calls.append(label)
        return {
            "label": label,
            "task_id": f"run-{label}",
            "job_id": f"job-{label}",
            "terminal_state": "completed",
            "bundle_sha": "abc123",
            "expected_bundle_sha": "abc123",
            "final_save_ref": None,
            "status": "infra_invalid",
        }

    def fail_audit_phase(*args, **kwargs):
        raise AssertionError("audit phase should not run for infra_invalid runs")

    monkeypatch.setattr(mod, "run_phase", fake_run_phase)
    monkeypatch.setattr(mod, "run_audit_phase", fail_audit_phase)

    rc = mod.main([
        "--baseline-ref", "https://github.com/org/bundle.git@abc123",
        "--candidate-ref", "https://github.com/org/bundle.git@def456",
        "--audit-ref", "https://github.com/org/bundle.git@audit123",
        "--suite", str(suite),
        "--output-dir", str(tmp_path / "reports"),
    ])

    assert rc == 1
    assert run_calls == ["baseline", "candidate"]
    assert (tmp_path / "reports" / f"audit-{mod.dt.date.today().isoformat()}.md").exists()


def test_run_phase_preserves_failed_job_bundle_sha(monkeypatch) -> None:
    mod = _load_run_audit()

    class Client:
        def post_event(self, data):
            self.data = data

        def get(self, path, **params):
            if path == "/jobs":
                return [{"role": "worker", "job_id": "job-1"}]
            if path == "/jobs/job-1/terminal":
                return {"state": "failed"}
            if path == "/events" and params.get("type") == "coordinator.job.failed":
                return {
                    "items": [
                        {
                            "data": {
                                "bundle_sha": "abc123",
                                "stage": "finalize",
                                "error": "Capability failed: timed out",
                            }
                        }
                    ]
                }
            if path == "/events":
                return {"items": []}
            raise AssertionError(path)

    run = mod.run_phase(
        Client(),
        label="candidate",
        repo="https://github.com/org/bundle.git",
        ref="abc123",
        case={"goal": "run", "task_env_ref": {}},
        timeout_seconds=1,
        poll_seconds=0,
    )

    assert run["status"] == "catastrophic_fail"
    assert run["bundle_sha"] == "abc123"
    assert run["failure"] == {
        "stage": "finalize",
        "error": "Capability failed: timed out",
    }
