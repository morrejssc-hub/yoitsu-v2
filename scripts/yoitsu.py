#!/usr/bin/env python3
"""Control-plane helper CLI for yoitsu-v2."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Iterator

import httpx
from dotenv import load_dotenv


_RESET = "\033[0m"
_DIM = "\033[2m"
_LAYER_COLOR = {
    "trigger": "\033[36m",
    "supervisor": "\033[34m",
    "orchestrator": "\033[35m",
    "coordinator": "\033[32m",
    "agent": "\033[33m",
    "trenni": "\033[90m",
}
_ID_PALETTE = [
    "\033[91m",
    "\033[93m",
    "\033[94m",
    "\033[95m",
    "\033[96m",
    "\033[92m",
    "\033[31m",
    "\033[37m",
]


def _client(base_url: str) -> httpx.Client:
    headers = {"Content-Type": "application/json"}
    push_key = os.environ.get("PASLOE_PUSH_KEY", "")
    if push_key:
        headers["Authorization"] = f"Bearer {push_key}"
    return httpx.Client(
        base_url=base_url.rstrip("/"),
        timeout=10.0,
        headers=headers,
    )


def _colorize(text: str, code: str, *, enabled: bool) -> str:
    return f"{code}{text}{_RESET}" if enabled and code else text


def _short_id(value: str, palette: dict[str, str], *, color: bool) -> str:
    short = value[:8]
    if not color or not value:
        return short
    if value not in palette:
        palette[value] = _ID_PALETTE[len(palette) % len(_ID_PALETTE)]
    return f"{palette[value]}{short}{_RESET}"


def _parse_since(spec: str) -> str:
    now = datetime.now(timezone.utc)
    if spec == "now":
        return now.isoformat()
    match = re.match(r"^-(\d+)([smhd])$", spec)
    if match:
        amount, unit = int(match.group(1)), match.group(2)
        delta = {
            "s": timedelta(seconds=amount),
            "m": timedelta(minutes=amount),
            "h": timedelta(hours=amount),
            "d": timedelta(days=amount),
        }[unit]
        return (now - delta).isoformat()
    return spec


def _summarize_event(event: dict) -> str:
    event_type = event.get("type", "")
    data = event.get("data") or {}

    def get(*keys: str, short: int = 0) -> str:
        for key in keys:
            value = data.get(key)
            if value is not None:
                text = str(value)
                return text[:short] if short else text
        return ""

    if event_type == "trigger.manual.received":
        goal = get("goal")[:50]
        bundle = get("bundle_url").rstrip("/").split("/")[-1]
        return f'goal="{goal}" role={get("role")} bundle={bundle}'

    if event_type in {
        "supervisor.job.queued",
        "supervisor.job.dequeued",
        "supervisor.job.launched",
    }:
        parts = [f"role={get('role')}"]
        if data.get("pod_id"):
            parts.append(f"pod={get('pod_id', short=12)}")
        return " ".join(parts)

    if event_type in {"supervisor.job.failed", "supervisor.job.crashed"}:
        parts: list[str] = []
        if data.get("reason"):
            parts.append(f"reason={get('reason')[:50]}")
        if data.get("code") is not None:
            parts.append(f"code={data['code']}")
        return " ".join(parts) or "no details"

    if event_type == "agent.llm.request":
        messages = data.get("messages") or data.get("msgs") or []
        count = len(messages) if isinstance(messages, list) else get("msgs")
        return f"model={get('model')} msgs={count}"

    if event_type == "agent.llm.response":
        parts = []
        for key, label in [
            ("input_tokens", "in"),
            ("output_tokens", "out"),
            ("latency_ms", "ms"),
        ]:
            if data.get(key) is not None:
                parts.append(f"{label}={data[key]}")
        return " ".join(parts) or json.dumps(data)[:60]

    if event_type == "agent.tool.called":
        name = get("tool", "name", "tool_name")
        args = data.get("args") or data.get("arguments") or {}
        keys = list(args.keys())[:4] if isinstance(args, dict) else []
        return f"tool={name} args_keys={keys}"

    if event_type == "agent.tool.result":
        name = get("tool", "name", "tool_name")
        ok = data.get("ok") if data.get("ok") is not None else (not bool(data.get("error")))
        return f"tool={name} ok={ok}"

    if event_type in {"agent.job.completed", "agent.job.failed"}:
        parts = []
        if data.get("iterations") is not None:
            parts.append(f"iterations={data['iterations']}")
        if data.get("reason"):
            parts.append(f"reason={get('reason')[:40]}")
        return " ".join(parts)

    if event_type.startswith("coordinator.stage."):
        parts = [f"stage={get('stage', 'stage_name')}"]
        if data.get("error"):
            parts.append(f"error={get('error')[:40]}")
        return " ".join(parts)

    if event_type.startswith("coordinator.capability."):
        parts = [f"name={get('name', 'capability')}"]
        if data.get("error"):
            parts.append(f"error={get('error')[:40]}")
        return " ".join(parts)

    if event_type == "coordinator.analyzer.result":
        return f"name={get('name', 'analyzer_name')} signal={get('signal', 'result', short=40)}"

    if event_type in {"coordinator.job.completed", "coordinator.job.failed"}:
        parts = []
        bundle_sha = get("bundle_sha", short=8)
        if bundle_sha:
            parts.append(f"sha={bundle_sha}")
        if data.get("reason"):
            parts.append(f"reason={get('reason')[:40]}")
        return " ".join(parts)

    if event_type.startswith("orchestrator.task."):
        return f"status={get('state', 'status')}"

    return json.dumps(data)[:80]


def _format_event(event: dict, *, color: bool, id_colors: dict[str, str]) -> str:
    ts_raw = event.get("ts", "")
    try:
        dt = datetime.fromisoformat(ts_raw)
        ts_str = dt.strftime("%H:%M:%S.") + f"{dt.microsecond // 1000:03d}"
    except Exception:
        ts_str = ts_raw[:12] if ts_raw else "??:??:??.???"

    event_type = event.get("type", "unknown")
    layer = event_type.split(".")[0] if "." in event_type else ""
    type_text = _colorize(f"{event_type:<42}", _LAYER_COLOR.get(layer, ""), enabled=color)

    data = event.get("data") or {}
    ids = []
    task_id = data.get("task_id", "")
    job_id = data.get("job_id", "")
    if task_id:
        ids.append(f"task={_short_id(task_id, id_colors, color=color)}")
    if job_id:
        ids.append(f"job={_short_id(job_id, id_colors, color=color)}")
    ids_text = f"  {' '.join(ids)}" if ids else ""

    summary = _colorize(_summarize_event(event), _DIM, enabled=color)
    return f"{ts_str}  {type_text}{ids_text}  {summary}"


def _iter_events(
    client: httpx.Client,
    *,
    since: str,
    type_prefix: str | None,
    poll: float,
) -> Iterator[dict]:
    cursor: str | None = None
    backoff = 1.0
    first = True

    while True:
        try:
            params: dict[str, object] = {"limit": 500}
            if first:
                params["since"] = since
            elif cursor:
                params["cursor"] = cursor
            if type_prefix:
                params["type_prefix"] = type_prefix

            response = client.get("/events", params=params)
            response.raise_for_status()
            body = response.json()
            items: list[dict] = body.get("items") or []
            new_cursor: str | None = body.get("cursor")

            backoff = 1.0
            first = False

            if items:
                cursor = new_cursor
                yield from items

            time.sleep(poll)
        except KeyboardInterrupt:
            return
        except Exception as exc:
            print(f"\r[tail] {exc} - retry in {backoff:.0f}s", file=sys.stderr)
            time.sleep(backoff)
            backoff = min(backoff * 2, 10.0)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="./scripts/yoitsu",
        description="Yoitsu v2 control-plane helper scripts",
    )
    parser.add_argument(
        "--pasloe-url",
        default="http://127.0.0.1:8080",
        metavar="URL",
        help="Pasloe event store URL",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    submit = sub.add_parser("submit", help="Submit a task trigger")
    submit.add_argument("--bundle-url", required=True, metavar="URL", help="Bundle git repository URL")
    submit.add_argument(
        "--bundle-ref",
        default="",
        metavar="REF",
        help="Immutable bundle commit/ref to checkout (defaults to remote main)",
    )
    submit.add_argument(
        "--workspace-repo",
        default="",
        metavar="URL",
        help="Workspace git repository URL (defaults to bundle-url)",
    )
    submit.add_argument("--goal", required=True, metavar="TEXT", help="Goal description")
    submit.add_argument("--role", default="worker", metavar="NAME", help="Role name")
    submit.add_argument("--task-id", default="", metavar="ID", help="Task ID (auto-generated if omitted)")
    submit.add_argument("--exit-role", default="", metavar="NAME", help="Default exit role")
    submit.add_argument(
        "--default-exit-role",
        dest="default_exit_role",
        default="",
        metavar="NAME",
        help="Alias for --exit-role",
    )
    submit.add_argument(
        "--task-env",
        default="",
        metavar="JSON_OR_PATH",
        help="task_env dict as JSON string, or path to bundle.yaml to auto-load task_environment",
    )

    status = sub.add_parser("status", help="Show task and job status")
    status.add_argument("--task-id", required=True, metavar="ID", help="Task ID to inspect")

    jobs = sub.add_parser("jobs", help="List recent job records")
    jobs.add_argument("--task-id", default="", metavar="ID", help="Filter by task ID")
    jobs.add_argument("--limit", type=int, default=20)

    tail = sub.add_parser("tail", help="Stream Pasloe events live")
    tail.add_argument(
        "--since",
        default="now",
        metavar="SPEC",
        help="Start time: now, -10m, -1h, or ISO timestamp",
    )
    tail.add_argument("--poll", type=float, default=1.0, metavar="SEC", help="Poll interval in seconds")
    tail.add_argument("--task", default="", metavar="ID", help="Filter by task ID")
    tail.add_argument("--job", default="", metavar="ID", help="Filter by job ID")
    tail.add_argument(
        "--layer",
        action="append",
        default=[],
        metavar="NAME",
        help="Show only this layer (repeatable)",
    )
    tail.add_argument(
        "--domain",
        action="append",
        default=[],
        metavar="NAME",
        help="Show only this domain (repeatable)",
    )
    tail.add_argument(
        "--type-prefix",
        default="",
        metavar="PREFIX",
        help="Server-side type_prefix filter",
    )
    tail.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="PREFIX",
        help="Exclude event type prefix (repeatable)",
    )
    tail.add_argument("--raw", action="store_true", help="Print raw JSON lines")
    tail.add_argument("--no-color", action="store_true", help="Disable ANSI colors")

    return parser


def _load_bundle_task_env(path_or_json: str) -> dict | None:
    """Load task_environment from a bundle.yaml file or parse JSON string.

    If the argument looks like a file path (ends with .yaml/.yml or exists
    on disk), treat it as a bundle.yaml path and extract the
    task_environment section, converting bundle keys to event-standard
    keys (save → save_ref, mods → mods_ref, acceptance → acceptance_ref).
    Otherwise, parse it as a JSON string (already expected in event format).
    """
    import os
    import yaml

    if not path_or_json:
        return None

    # Try as file path first
    if path_or_json.endswith(('.yaml', '.yml')) or os.path.isfile(path_or_json):
        try:
            with open(path_or_json) as f:
                bundle = yaml.safe_load(f) or {}
            env = bundle.get("task_environment")
            if isinstance(env, dict):
                # Convert bundle keys to event-standard keys
                result: dict = {}
                save = env.get("save")
                if isinstance(save, dict):
                    result["save_ref"] = {
                        "uri": save.get("uri", ""),
                        "digest": save.get("digest", ""),
                        "size": save.get("size", 0),
                    }
                mods = env.get("mods")
                if isinstance(mods, dict):
                    result["mods_ref"] = mods
                for key in ("factorio_version", "scenario"):
                    if env.get(key):
                        result[key] = env[key]
                if env.get("map_seed") is not None:
                    result["map_seed"] = str(env["map_seed"])
                acceptance = env.get("acceptance")
                if isinstance(acceptance, dict):
                    result["acceptance_ref"] = {
                        "repo": acceptance.get("repo", ""),
                        "sha": acceptance.get("sha", ""),
                    }
                    if acceptance.get("path"):
                        result["acceptance_ref"]["path"] = acceptance["path"]
                budget = env.get("budget")
                if isinstance(budget, dict):
                    result["budget"] = {
                        k: v for k, v in budget.items()
                        if k in ("wall_seconds", "ticks") and v is not None
                    }
                return result
        except Exception:
            pass
        return None

    # Try as JSON
    try:
        parsed = json.loads(path_or_json)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    return None


def _cmd_submit(args: argparse.Namespace) -> int:
    task_id = args.task_id or str(uuid.uuid4())
    workspace_repo = args.workspace_repo or args.bundle_url
    default_exit_role = args.default_exit_role or args.exit_role or args.role

    # Load task_env from --task-env arg (bundle.yaml or JSON)
    task_env = _load_bundle_task_env(args.task_env)

    payload = {
        "type": "trigger.manual.received",
        "data": {
            "task_id": task_id,
            "goal": args.goal,
            "bundle_url": args.bundle_url,
            "bundle_ref": args.bundle_ref,
            "workspace_repo": workspace_repo,
            "role": args.role,
            "default_exit_role": default_exit_role,
        },
    }
    if task_env:
        payload["data"]["task_env"] = task_env

    with _client(args.pasloe_url) as client:
        response = client.post("/events", json=payload)
        response.raise_for_status()
        event = response.json()

    print("Submitted trigger")
    print(f"  task_id  : {task_id}")
    print(f"  event_id : {event['id']}")
    print(f"  bundle   : {args.bundle_url}")
    if args.bundle_ref:
        print(f"  ref      : {args.bundle_ref}")
    print(f"  workspace: {workspace_repo}")
    print(f"  role     : {args.role}")
    if task_env:
        print(f"  task_env : {json.dumps(task_env)[:120]}")
    print("")
    print("Track status with:")
    print(f"  ./scripts/yoitsu status --task-id {task_id}")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    with _client(args.pasloe_url) as client:
        task_response = client.get("/tasks", params={"task_id": args.task_id, "limit": 10})
        task_response.raise_for_status()
        tasks = task_response.json()

        jobs_response = client.get("/jobs", params={"task_id": args.task_id, "limit": 50})
        jobs_response.raise_for_status()
        job_rows = jobs_response.json()

        if tasks:
            latest = tasks[0]
            state = latest.get("state") or latest.get("status") or "unknown"
            goal = latest.get("goal") or "?"
            print(f"Task {args.task_id}")
            print(f"  state  : {state}")
            print(f"  goal   : {goal}")
        else:
            print(f"Task {args.task_id} (no task rows found)")

        if not job_rows:
            print("  jobs   : (none)")
            return 0

        grouped: dict[str, list[dict]] = {}
        for row in job_rows:
            job_id = row.get("job_id") or "?"
            grouped.setdefault(job_id, []).append(row)

        print(f"\nJobs ({len(grouped)} total):")
        for job_id, rows in grouped.items():
            terminal_response = client.get(f"/jobs/{job_id}/terminal")
            terminal_response.raise_for_status()
            terminal = terminal_response.json()
            state = terminal.get("state", "?")
            cause = terminal.get("cause") or ""
            role = next((row.get("role") for row in rows if row.get("role")), "?")
            suffix = f"/{cause}" if cause else ""
            print(f"  {job_id[:16]}...  role={role:12}  terminal={state}{suffix}")
    return 0


def _cmd_jobs(args: argparse.Namespace) -> int:
    params: dict[str, object] = {"limit": args.limit}
    if args.task_id:
        params["task_id"] = args.task_id

    with _client(args.pasloe_url) as client:
        response = client.get("/jobs", params=params)
        response.raise_for_status()
        rows = response.json()

    if not rows:
        print("No job rows found.")
        return 0

    print(f"{'JOB_ID':18} {'LAYER':12} {'STATE':14} {'ROLE':12} {'TS'}")
    print("-" * 80)
    for row in rows:
        ts = (row.get("ts") or "")[:19]
        print(
            f"{(row.get('job_id') or '?')[:16]:18} "
            f"{(row.get('layer') or '?'):12} "
            f"{(row.get('state') or '?'):14} "
            f"{(row.get('role') or ''):12} "
            f"{ts}"
        )
    return 0


def _cmd_tail(args: argparse.Namespace) -> int:
    since = _parse_since(args.since)
    color = sys.stdout.isatty() and not args.no_color and not args.raw
    layers = set(args.layer) if args.layer else set()
    domains = set(args.domain) if args.domain else set()
    excludes = args.exclude or []
    id_colors: dict[str, str] = {}

    with _client(args.pasloe_url) as client:
        try:
            for event in _iter_events(
                client,
                since=since,
                type_prefix=args.type_prefix or None,
                poll=args.poll,
            ):
                event_type = event.get("type", "")
                parts = event_type.split(".")
                layer = parts[0] if parts else ""
                domain = parts[1] if len(parts) > 1 else ""

                if layers and layer not in layers:
                    continue
                if domains and domain not in domains:
                    continue
                if any(event_type.startswith(prefix) for prefix in excludes):
                    continue

                data = event.get("data") or {}
                if args.task and data.get("task_id") != args.task:
                    continue
                if args.job and data.get("job_id") != args.job:
                    continue

                if args.raw:
                    print(json.dumps(event), flush=True)
                else:
                    print(_format_event(event, color=color, id_colors=id_colors), flush=True)
        except KeyboardInterrupt:
            pass

    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "submit":
            return _cmd_submit(args)
        if args.command == "status":
            return _cmd_status(args)
        if args.command == "jobs":
            return _cmd_jobs(args)
        if args.command == "tail":
            return _cmd_tail(args)
    except httpx.HTTPError as exc:
        print(f"HTTP error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"OS error: {exc}", file=sys.stderr)
        return 1

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
