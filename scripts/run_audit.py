from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import yaml


def parse_bundle_ref(value: str) -> tuple[str, str]:
    repo, sep, ref = value.rpartition("@")
    if not sep or not repo or not ref:
        raise ValueError("bundle ref must use <repo>@<sha>")
    return repo, ref


def classify_run_result(
    *,
    expected_bundle_ref: str,
    completed_bundle_sha: str | None,
    final_save_ref: dict[str, Any] | None,
    terminal_state: str,
) -> str:
    if terminal_state != "completed":
        return "catastrophic_fail"
    if not completed_bundle_sha or completed_bundle_sha != expected_bundle_ref:
        return "infra_invalid"
    if not final_save_ref:
        return "infra_invalid"
    for key in ("uri", "digest", "size"):
        if key not in final_save_ref:
            return "infra_invalid"
    return "ok"


class Pasloe:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def post_event(self, data: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps({
            "source_id": "yoitsu-audit",
            "type": "trigger.manual.received",
            "data": data,
        }).encode()
        request = Request(
            f"{self.base_url}/events",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=15) as response:
            return json.loads(response.read())

    def get(self, path: str, **params: object) -> Any:
        query = urlencode({k: v for k, v in params.items() if v is not None})
        url = f"{self.base_url}{path}"
        if query:
            url = f"{url}?{query}"
        with urlopen(url, timeout=15) as response:
            return json.loads(response.read())


def submit_task(
    client: Pasloe,
    *,
    task_id: str,
    bundle_url: str,
    bundle_ref: str,
    role: str,
    goal: str,
    task_env: dict[str, Any],
) -> None:
    client.post_event({
        "task_id": task_id,
        "goal": goal,
        "bundle_url": bundle_url,
        "bundle_ref": bundle_ref,
        "role": role,
        "default_exit_role": role,
        "task_env": task_env,
    })


def wait_for_job(
    client: Pasloe,
    *,
    task_id: str,
    role: str,
    timeout_seconds: int,
    poll_seconds: float,
) -> tuple[str, str]:
    deadline = time.monotonic() + timeout_seconds
    last_state = "indeterminate"
    last_job_id = ""
    while time.monotonic() < deadline:
        rows = client.get("/jobs", task_id=task_id, limit=100)
        job_ids = []
        for row in rows:
            if row.get("role") == role or role == "":
                jid = row.get("job_id")
                if jid and jid not in job_ids:
                    job_ids.append(jid)
        for job_id in job_ids:
            terminal = client.get(f"/jobs/{job_id}/terminal")
            state = terminal.get("state", "indeterminate")
            last_state = state
            last_job_id = job_id
            if state in ("completed", "failed"):
                return job_id, state
        time.sleep(poll_seconds)
    raise TimeoutError(
        f"task {task_id} did not reach a terminal {role} job state "
        f"(last_job_id={last_job_id}, last_state={last_state})"
    )


def first_event_data(client: Pasloe, *, job_id: str, event_type: str) -> dict[str, Any] | None:
    events = client.get("/events", job_id=job_id, type=event_type, limit=100)
    for event in events.get("items") or []:
        data = event.get("data")
        if isinstance(data, dict):
            return data
    return None


def capability_details(client: Pasloe, *, job_id: str, name: str) -> dict[str, Any] | None:
    events = client.get(
        "/events",
        job_id=job_id,
        type="coordinator.capability.completed",
        limit=500,
    )
    for event in events.get("items") or []:
        data = event.get("data") or {}
        if data.get("name") == name and isinstance(data.get("details"), dict):
            return data["details"]
    return None


def run_phase(
    client: Pasloe,
    *,
    label: str,
    repo: str,
    ref: str,
    case: dict[str, Any],
    timeout_seconds: int,
    poll_seconds: float,
) -> dict[str, Any]:
    task_id = f"audit-{label}-{uuid.uuid4().hex[:8]}"
    submit_task(
        client,
        task_id=task_id,
        bundle_url=repo,
        bundle_ref=ref,
        role="worker",
        goal=str(case["goal"]),
        task_env=dict(case["task_env_ref"]),
    )
    job_id, terminal = wait_for_job(
        client,
        task_id=task_id,
        role="worker",
        timeout_seconds=timeout_seconds,
        poll_seconds=poll_seconds,
    )
    completed = first_event_data(client, job_id=job_id, event_type="coordinator.job.completed")
    failed = first_event_data(client, job_id=job_id, event_type="coordinator.job.failed")
    final_details = capability_details(client, job_id=job_id, name="factorio.final_save_ref")
    final_save_ref = None
    if final_details:
        final_save_ref = final_details.get("final_save_ref")
    terminal_event = completed or failed or {}
    completed_sha = terminal_event.get("bundle_sha")
    status = classify_run_result(
        expected_bundle_ref=ref,
        completed_bundle_sha=completed_sha,
        final_save_ref=final_save_ref,
        terminal_state=terminal,
    )
    result = {
        "label": label,
        "task_id": task_id,
        "job_id": job_id,
        "terminal_state": terminal,
        "bundle_sha": completed_sha,
        "expected_bundle_sha": ref,
        "final_save_ref": final_save_ref,
        "status": status,
    }
    if failed:
        result["failure"] = {
            "stage": failed.get("stage"),
            "error": failed.get("error"),
        }
    return result


def run_audit_phase(
    client: Pasloe,
    *,
    label: str,
    audit_repo: str,
    audit_ref: str,
    case: dict[str, Any],
    final_save_ref: dict[str, Any],
    timeout_seconds: int,
    poll_seconds: float,
) -> dict[str, Any]:
    task_id = f"audit-check-{label}-{uuid.uuid4().hex[:8]}"
    task_env = dict(case["task_env_ref"])
    task_env["case_id"] = case["id"]
    task_env["save_ref"] = final_save_ref
    submit_task(
        client,
        task_id=task_id,
        bundle_url=audit_repo,
        bundle_ref=audit_ref,
        role="auditor",
        goal=f"Audit {label} final save for case {case['id']}",
        task_env=task_env,
    )
    job_id, terminal = wait_for_job(
        client,
        task_id=task_id,
        role="auditor",
        timeout_seconds=timeout_seconds,
        poll_seconds=poll_seconds,
    )
    details = capability_details(client, job_id=job_id, name="factorio.audit_result")
    completed = first_event_data(client, job_id=job_id, event_type="coordinator.job.completed")
    if terminal != "completed" or not details:
        status = "infra_invalid"
        passed = False
    else:
        passed = bool(details.get("pass"))
        status = "ok" if passed else "audit_fail"
    return {
        "label": label,
        "task_id": task_id,
        "job_id": job_id,
        "terminal_state": terminal,
        "bundle_sha": (completed or {}).get("bundle_sha"),
        "audit_result": details,
        "status": status,
        "pass": passed,
    }


def load_case(suite_path: Path, case_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    with open(suite_path) as f:
        suite = yaml.safe_load(f) or {}
    for case in suite.get("cases") or []:
        if case.get("id") == case_id:
            return suite, case
    raise KeyError(f"case not found in {suite_path}: {case_id}")


def current_tree_sha(path: Path, ref: str, subpath: str = "audit") -> str:
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", f"{ref}:{subpath}"],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _ref_value(value: object) -> str:
    if isinstance(value, dict):
        return str(value.get("uri") or "")
    return ""


def _audit_pass(result: dict[str, Any], label: str) -> str:
    audit = (result.get("audits") or {}).get(label) or {}
    if audit.get("status") == "ok":
        return "yes"
    if audit.get("status") == "audit_fail":
        return "no"
    run = (result.get("runs") or {}).get(label) or {}
    return str(run.get("status") or audit.get("status") or "not_run")


def write_markdown_report(result: dict[str, Any], output_path: Path, json_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[str] = []
    metric_keys: list[str] = []
    for label in ("baseline", "candidate"):
        run = (result.get("runs") or {}).get(label) or {}
        audit = (result.get("audits") or {}).get(label) or {}
        audit_result = audit.get("audit_result") if isinstance(audit.get("audit_result"), dict) else {}
        metrics = audit_result.get("metrics") if isinstance(audit_result, dict) else {}
        if not isinstance(metrics, dict):
            metrics = {}
        for key in sorted(metrics):
            if key not in metric_keys:
                metric_keys.append(key)
        rows.append(
            "| {label} | {bundle_sha} | {run_task_id} | {final_save_ref} | "
            "{audit_task_id} | {audit_tree_sha} | {suite_version} | {case_id} | "
            "{result_json} | {passed} |".format(
                label=label,
                bundle_sha=run.get("bundle_sha") or "",
                run_task_id=run.get("task_id") or "",
                final_save_ref=_ref_value(run.get("final_save_ref")),
                audit_task_id=audit.get("task_id") or "",
                audit_tree_sha=result.get("audit_tree_sha") or "",
                suite_version=result.get("suite_version", ""),
                case_id=result.get("case_id") or "",
                result_json=json_path.as_posix(),
                passed=_audit_pass(result, label),
            )
        )

    metrics_rows: list[str] = []
    for label in ("baseline", "candidate"):
        run = (result.get("runs") or {}).get(label) or {}
        audit = (result.get("audits") or {}).get(label) or {}
        audit_result = audit.get("audit_result") if isinstance(audit.get("audit_result"), dict) else {}
        metrics = audit_result.get("metrics") if isinstance(audit_result, dict) else {}
        if not isinstance(metrics, dict):
            metrics = {}
        metric_values = " | ".join(str(metrics.get(key, "")) for key in metric_keys)
        metric_suffix = f" | {metric_values}" if metric_values else ""
        metrics_rows.append(
            "| {bundle_sha}{metric_suffix} |".format(
                bundle_sha=run.get("bundle_sha") or "",
                metric_suffix=metric_suffix,
            )
        )
    metrics_header = "| bundle_sha |"
    metrics_divider = "|---|"
    if metric_keys:
        metrics_header = f"| bundle_sha | {' | '.join(metric_keys)} |"
        metrics_divider = f"|---|{'|'.join('---' for _ in metric_keys)}|"

    output_path.write_text(
        "\n".join([
            f"# Audit Report {output_path.stem.removeprefix('audit-')}",
            "",
            "## Runs",
            "| label | bundle_sha | run_task_id | final_save_ref | audit_task_id | audit_tree_sha | suite_version | case_id | result_json | pass |",
            "|---|---|---|---|---|---|---|---|---|---|",
            *rows,
            "",
            "## Metrics Detail",
            metrics_header,
            metrics_divider,
            *metrics_rows,
            "",
            "## Observations",
            "- Generated by scripts/run-audit.sh; inspect the JSON result for raw details.",
            "",
            "## Next",
            "- Fill this in after reviewing the run outcome.",
            "",
        ]),
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the manual Evolution Audit v0 flow")
    parser.add_argument("--baseline-ref", required=True, help="<repo>@<sha>")
    parser.add_argument("--candidate-ref", required=True, help="<repo>@<sha>")
    parser.add_argument("--audit-ref", required=True, help="<repo>@<sha> for the fixed audit suite")
    parser.add_argument("--case", default="bootstrap-base")
    parser.add_argument("--suite", default="factorio-bundle/audit/suite.yaml")
    parser.add_argument("--pasloe-url", default="http://127.0.0.1:8080")
    parser.add_argument("--output-dir", default="docs/reports")
    parser.add_argument("--report-id", help="Report id suffix; defaults to today's YYYY-MM-DD")
    parser.add_argument("--timeout-seconds", type=int, default=7200)
    parser.add_argument("--poll-seconds", type=float, default=10.0)
    args = parser.parse_args(argv)

    baseline_repo, baseline_ref = parse_bundle_ref(args.baseline_ref)
    candidate_repo, candidate_ref = parse_bundle_ref(args.candidate_ref)
    audit_repo, audit_ref = parse_bundle_ref(args.audit_ref)
    suite_path = Path(args.suite)
    suite, case = load_case(suite_path, args.case)
    client = Pasloe(args.pasloe_url)

    result: dict[str, Any] = {
        "suite_version": suite.get("version", 0),
        "case_id": args.case,
        "audit_tree_sha": current_tree_sha(suite_path.parent.parent, audit_ref),
        "runs": {},
        "audits": {},
    }

    for label, repo, ref in (
        ("baseline", baseline_repo, baseline_ref),
        ("candidate", candidate_repo, candidate_ref),
    ):
        print(f"==> submitting {label} run {repo}@{ref}", flush=True)
        run = run_phase(
            client,
            label=label,
            repo=repo,
            ref=ref,
            case=case,
            timeout_seconds=args.timeout_seconds,
            poll_seconds=args.poll_seconds,
        )
        result["runs"][label] = run
        if run["status"] != "ok":
            print(f"==> {label} run classified as {run['status']}", flush=True)
            continue
        print(f"==> submitting {label} auditor task", flush=True)
        result["audits"][label] = run_audit_phase(
            client,
            label=label,
            audit_repo=audit_repo,
            audit_ref=audit_ref,
            case=case,
            final_save_ref=run["final_save_ref"],
            timeout_seconds=args.timeout_seconds,
            poll_seconds=args.poll_seconds,
        )

    report_id = args.report_id or dt.date.today().isoformat()
    report_dir = Path(args.output_dir) / f"audit-{report_id}"
    report_dir.mkdir(parents=True, exist_ok=True)
    output_path = report_dir / f"{args.case}.json"
    output_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    markdown_path = Path(args.output_dir) / f"audit-{report_id}.md"
    write_markdown_report(result, markdown_path, output_path.relative_to(Path(args.output_dir)))
    print(f"wrote {output_path}")
    print(f"wrote {markdown_path}")

    bad = [
        entry["status"]
        for section in ("runs", "audits")
        for entry in result[section].values()
        if entry.get("status") not in ("ok", None)
    ]
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
