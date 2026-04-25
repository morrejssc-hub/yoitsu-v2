from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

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


def test_audit_outcome_treats_audit_fail_as_semantic_fail() -> None:
    mod = _load_run_audit()

    result = {
        "runs": {
            "baseline": {"status": "ok"},
            "candidate": {"status": "ok"},
        },
        "audits": {
            "baseline": {"status": "audit_fail", "pass": False},
            "candidate": {"status": "audit_fail", "pass": False},
        },
    }

    assert mod._audit_outcome(result) == "fail"


def test_audit_outcome_keeps_infra_invalid_for_bad_run() -> None:
    mod = _load_run_audit()

    result = {
        "runs": {
            "baseline": {"status": "infra_invalid"},
            "candidate": {"status": "ok"},
        },
        "audits": {
            "candidate": {"status": "audit_fail", "pass": False},
        },
    }

    assert mod._audit_outcome(result) == "infra_invalid"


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
    assert client.data["task_env"]["audit_run"] is True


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

    class Client:
        def __init__(self) -> None:
            self.events = []

        def append_event(self, event_type, data):
            self.events.append((event_type, data))
            return {"id": "evt"}

    client = Client()
    monkeypatch.setattr(mod, "Pasloe", lambda url: client)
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
    assert client.events == []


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


def test_main_honors_report_id(monkeypatch, tmp_path: Path) -> None:
    mod = _load_run_audit()
    suite = tmp_path / "suite.yaml"
    suite.write_text(
        """
version: 0
cases:
  - id: bootstrap-smoke
    goal: run
    task_env_ref: {}
""",
        encoding="utf-8",
    )

    class Client:
        def append_event(self, event_type, data):
            return {"id": "evt"}

    monkeypatch.setattr(mod, "Pasloe", lambda url: Client())
    monkeypatch.setattr(mod, "current_tree_sha", lambda path, ref: "audit-tree")
    monkeypatch.setattr(
        mod,
        "run_phase",
        lambda client, *, label, **kwargs: {
            "label": label,
            "task_id": f"run-{label}",
            "job_id": f"job-{label}",
            "terminal_state": "completed",
            "bundle_sha": "abc123",
            "expected_bundle_sha": "abc123",
            "final_save_ref": None,
            "status": "infra_invalid",
        },
    )

    rc = mod.main([
        "--baseline-ref", "https://github.com/org/bundle.git@abc123",
        "--candidate-ref", "https://github.com/org/bundle.git@abc123",
        "--audit-ref", "https://github.com/org/bundle.git@abc123",
        "--case", "bootstrap-smoke",
        "--suite", str(suite),
        "--output-dir", str(tmp_path / "reports"),
        "--report-id", "2026-04-24-smoke",
    ])

    assert rc == 1
    assert (tmp_path / "reports" / "audit-2026-04-24-smoke.md").exists()
    assert (tmp_path / "reports" / "audit-2026-04-24-smoke" / "bootstrap-smoke.json").exists()


def test_run_audit_phase_marks_auditor_task_as_audit_run(monkeypatch) -> None:
    mod = _load_run_audit()

    class Client:
        def __init__(self) -> None:
            self.data = None

        def post_event(self, data):
            self.data = data

    client = Client()
    monkeypatch.setattr(mod, "wait_for_job", lambda *args, **kwargs: ("job-audit", "completed"))
    monkeypatch.setattr(
        mod,
        "capability_details",
        lambda *args, **kwargs: {"pass": True, "metrics": {}},
    )
    monkeypatch.setattr(
        mod,
        "first_event_data",
        lambda *args, **kwargs: {"bundle_sha": "a" * 40},
    )

    mod.run_audit_phase(
        client,
        label="candidate",
        audit_repo="repo",
        audit_ref="a" * 40,
        case={"id": "bootstrap-base", "task_env_ref": {}},
        final_save_ref={"uri": "s3://save", "digest": "sha256:x", "size": 1},
        timeout_seconds=1,
        poll_seconds=0,
    )

    assert client.data["task_env"]["audit_run"] is True
    assert client.data["task_env"]["case_id"] == "bootstrap-base"


def test_resolve_ref_args_reads_trenni_projection(monkeypatch) -> None:
    mod = _load_run_audit()
    baseline = "a" * 40
    candidate = "b" * 40
    args = SimpleNamespace(
        baseline_ref=None,
        candidate_ref=None,
        bundle_repo="git@github.com:org/bundle.git",
        trenni_url="http://trenni",
    )
    monkeypatch.setattr(
        mod,
        "get_evolution_state",
        lambda url: {
            "accepted_baseline_sha": baseline,
            "recommended_audit_candidate_sha": candidate,
        },
    )

    assert mod._resolve_ref_args(args) == (
        f"git@github.com:org/bundle.git@{baseline}",
        f"git@github.com:org/bundle.git@{candidate}",
    )


def test_markdown_report_uses_dynamic_metric_columns(tmp_path: Path) -> None:
    mod = _load_run_audit()
    output = tmp_path / "audit-smoke.md"

    mod.write_markdown_report(
        {
            "case_id": "bootstrap-smoke",
            "suite_version": 0,
            "audit_tree_sha": "tree",
            "runs": {
                "baseline": {"bundle_sha": "abc", "task_id": "run-b", "final_save_ref": {"uri": "s3://x"}},
                "candidate": {"bundle_sha": "def", "task_id": "run-c", "final_save_ref": {"uri": "s3://y"}},
            },
            "audits": {
                "baseline": {
                    "task_id": "audit-b",
                    "status": "ok",
                    "audit_result": {
                        "metrics": {
                            "wooden_chest_count": 1,
                            "must_complete": True,
                        }
                    },
                },
                "candidate": {
                    "task_id": "audit-c",
                    "status": "ok",
                    "audit_result": {
                        "metrics": {
                            "wooden_chest_count": 1,
                            "must_complete": True,
                        }
                    },
                },
            },
        },
        output,
        Path("audit-smoke/bootstrap-smoke.json"),
    )

    text = output.read_text()
    assert "| bundle_sha | must_complete | wooden_chest_count |" in text
    assert "| abc | True | 1 |" in text
