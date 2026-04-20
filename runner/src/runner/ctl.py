"""yoitsu-ctl — control plane CLI for yoitsu-v2.

Commands:
  submit   Submit a trigger event to start a new Task
  status   Show status of a Task and its Jobs
  jobs     List recent Job events
"""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import datetime

from dotenv import load_dotenv
from loguru import logger

from yoitsu_contracts.client import PasloeClient
from yoitsu_contracts.events import EventTypes


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yoitsu",
        description="Yoitsu v2 control plane CLI",
    )
    parser.add_argument(
        "--pasloe-url", default="http://127.0.0.1:8080", metavar="URL",
        help="Pasloe event store URL",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # submit
    p_submit = sub.add_parser("submit", help="Submit a task trigger")
    p_submit.add_argument("--bundle-url", required=True, metavar="URL",
                          help="Bundle git repository URL")
    p_submit.add_argument("--workspace-repo", default="", metavar="URL",
                          help="Workspace git repository URL (defaults to bundle-url)")
    p_submit.add_argument("--goal", required=True, metavar="TEXT",
                          help="Goal description")
    p_submit.add_argument("--role", default="worker", metavar="NAME",
                          help="Role name (default: worker)")
    p_submit.add_argument("--exit-role", default="", metavar="NAME",
                          help="Exit role that determines task completion (defaults to --role)")
    p_submit.add_argument("--task-id", default="", metavar="ID",
                          help="Task ID (auto-generated if omitted)")

    # status
    p_status = sub.add_parser("status", help="Show Task and Job status")
    p_status.add_argument("--task-id", required=True, metavar="ID",
                          help="Task ID to inspect")

    # jobs
    p_jobs = sub.add_parser("jobs", help="List recent job events")
    p_jobs.add_argument("--task-id", default="", metavar="ID",
                        help="Filter by task ID")
    p_jobs.add_argument("--limit", type=int, default=20)

    # tail
    p_tail = sub.add_parser("tail", help="Stream Pasloe events live")
    p_tail.add_argument("--since", default="now", metavar="SPEC",
                        help="Start time: 'now', '-10m', '-1h', or ISO timestamp (default: now)")
    p_tail.add_argument("--poll", type=float, default=1.0, metavar="SEC",
                        help="Poll interval in seconds (default: 1.0)")
    p_tail.add_argument("--task", default="", metavar="ID",
                        help="Filter by task ID (client-side)")
    p_tail.add_argument("--job", default="", metavar="ID",
                        help="Filter by job ID (client-side)")
    p_tail.add_argument("--layer", action="append", default=[], metavar="NAME",
                        help="Show only this layer (repeatable): supervisor, coordinator, agent, …")
    p_tail.add_argument("--domain", action="append", default=[], metavar="NAME",
                        help="Show only this domain (repeatable): job, llm, tool, analyzer, …")
    p_tail.add_argument("--type-prefix", default="", metavar="PREFIX",
                        help="Server-side type_prefix filter (reduces network traffic)")
    p_tail.add_argument("--exclude", action="append", default=[], metavar="PREFIX",
                        help="Exclude event type prefix (repeatable, client-side)")
    p_tail.add_argument("--raw", action="store_true",
                        help="Print raw JSON (one event per line, for piping to jq)")
    p_tail.add_argument("--no-color", action="store_true",
                        help="Disable ANSI colors")

    return parser


def cmd_submit(args: argparse.Namespace, client: PasloeClient) -> int:
    task_id = args.task_id or str(uuid.uuid4())
    workspace_repo = args.workspace_repo or args.bundle_url
    event_id = client.append_event(EventTypes.TRIGGER_MANUAL_RECEIVED, data={
        "task_id": task_id,
        "goal": args.goal,
        "bundle_url": args.bundle_url,
        "workspace_repo": workspace_repo,
        "role": args.role,
        "default_exit_role": args.exit_role or args.role,
    })
    print(f"Submitted trigger")
    print(f"  task_id  : {task_id}")
    print(f"  event_id : {event_id}")
    print(f"  bundle   : {args.bundle_url}")
    print(f"  workspace: {workspace_repo}")
    print(f"  role     : {args.role}")
    print(f"\nTrack status with:")
    print(f"  yoitsu status --task-id {task_id}")
    return 0


def cmd_status(args: argparse.Namespace, client: PasloeClient) -> int:
    task_id = args.task_id

    # Fetch task events
    try:
        resp = client._client.get("/tasks", params={"task_id": task_id, "limit": 10})  # type: ignore[union-attr]
        resp.raise_for_status()
        task_events = resp.json()
    except Exception as exc:
        logger.error(f"Failed to fetch task: {exc}")
        task_events = []

    if task_events:
        latest = task_events[0]
        print(f"Task {task_id[:16]}…")
        print(f"  state  : {latest.get('state', '?')}")
        print(f"  goal   : {latest.get('goal', '?')}")
    else:
        print(f"Task {task_id[:16]}… (no task events found)")

    # Fetch job events
    try:
        resp = client._client.get("/jobs", params={"task_id": task_id, "limit": 50})  # type: ignore[union-attr]
        resp.raise_for_status()
        job_events = resp.json()
    except Exception as exc:
        logger.error(f"Failed to fetch jobs: {exc}")
        job_events = []

    if not job_events:
        print("  jobs   : (none)")
        return 0

    # Group by job_id and show terminal state
    jobs: dict[str, list[dict]] = {}
    for ev in job_events:
        jid = ev.get("job_id", "?")
        jobs.setdefault(jid, []).append(ev)

    print(f"\nJobs ({len(jobs)} total):")
    for job_id, events in jobs.items():
        # Synthesize terminal state locally
        seen = {ev.get("event_type", "") for ev in events}
        from yoitsu_contracts.client import PasloeClient as _
        try:
            terminal = client.get_job_terminal(job_id)
            state = terminal.get("state", "?")
            cause = terminal.get("cause") or ""
        except Exception:
            state = "?"
            cause = ""

        role = next((ev.get("role") for ev in events if ev.get("role")), "?")
        layer_states = [(ev.get("layer", "?"), ev.get("state", "?")) for ev in events]
        print(f"  {job_id[:16]}…  role={role:12}  terminal={state}{f'/{cause}' if cause else ''}")
    return 0


def cmd_jobs(args: argparse.Namespace, client: PasloeClient) -> int:
    params: dict = {"limit": args.limit}
    if args.task_id:
        params["task_id"] = args.task_id
    try:
        resp = client._client.get("/jobs", params=params)  # type: ignore[union-attr]
        resp.raise_for_status()
        events = resp.json()
    except Exception as exc:
        logger.error(f"Failed to fetch jobs: {exc}")
        return 1

    if not events:
        print("No job events found.")
        return 0

    print(f"{'JOB_ID':18} {'LAYER':12} {'STATE':14} {'ROLE':12} {'TS'}")
    print("-" * 80)
    for ev in events:
        ts = ev.get("ts", "")[:19] if ev.get("ts") else ""
        print(
            f"{ev.get('job_id','?')[:16]:18} "
            f"{ev.get('layer','?'):12} "
            f"{ev.get('state','?'):14} "
            f"{ev.get('role','?') or '':12} "
            f"{ts}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)

    logger.remove()
    logger.add(sys.stderr, level="WARNING", format="{level}: {message}")

    client = PasloeClient(args.pasloe_url, source_id="yoitsu-ctl")

    if args.command == "tail":
        from runner.tail import tail
        return tail(args)

    try:
        if args.command == "submit":
            return cmd_submit(args, client)
        elif args.command == "status":
            return cmd_status(args, client)
        elif args.command == "jobs":
            return cmd_jobs(args, client)
        else:
            parser.print_help()
            return 1
    finally:
        client.close()
