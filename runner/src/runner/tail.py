"""yoitsu tail — live Pasloe event stream pretty-printer."""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Iterator

import httpx

_R = "\033[0m"
_DIM = "\033[2m"
_LAYER_COLOR = {
    "trigger":      "\033[36m",
    "supervisor":   "\033[34m",
    "orchestrator": "\033[35m",
    "coordinator":  "\033[32m",
    "agent":        "\033[33m",
    "capability":   "\033[90m",
}
_ID_PALETTE = ["\033[91m", "\033[93m", "\033[94m", "\033[95m", "\033[96m", "\033[92m", "\033[31m", "\033[37m"]


def _c(text: str, code: str, *, on: bool) -> str:
    return f"{code}{text}{_R}" if on else text


def _id_str(id_: str, palette: dict[str, str], *, color: bool) -> str:
    short = id_[:8]
    if not color or not id_:
        return short
    if id_ not in palette:
        palette[id_] = _ID_PALETTE[len(palette) % len(_ID_PALETTE)]
    return f"{palette[id_]}{short}{_R}"


def _parse_since(spec: str) -> str:
    now = datetime.now(timezone.utc)
    if spec == "now":
        return now.isoformat()
    m = re.match(r"^-(\d+)([smhd])$", spec)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {"s": timedelta(seconds=n), "m": timedelta(minutes=n),
                 "h": timedelta(hours=n), "d": timedelta(days=n)}[unit]
        return (now - delta).isoformat()
    return spec


def _summarize(event: dict) -> str:
    t = event.get("type", "")
    d = event.get("data") or {}

    def g(*keys: str, short: int = 0) -> str:
        for k in keys:
            v = d.get(k)
            if v is not None:
                s = str(v)
                return s[:short] if short else s
        return ""

    if t == "trigger.manual.received":
        goal = g("goal")[:50]
        bundle = g("bundle_url").rstrip("/").split("/")[-1]
        return f'goal="{goal}" role={g("role")} bundle={bundle}'

    if t in ("supervisor.job.queued", "supervisor.job.dequeued", "supervisor.job.launched"):
        parts = [f"role={g('role')}"]
        if d.get("pod_id"):
            parts.append(f"pod={g('pod_id', short=12)}")
        return " ".join(parts)

    if t in ("supervisor.job.failed", "supervisor.job.crashed"):
        parts = []
        if d.get("reason"):
            parts.append(f"reason={g('reason')[:50]}")
        if d.get("code") is not None:
            parts.append(f"code={d['code']}")
        return " ".join(parts) or "no details"

    if t == "agent.llm.request":
        msgs = d.get("messages") or d.get("msgs") or []
        count = len(msgs) if isinstance(msgs, list) else g("msgs")
        return f"model={g('model')} msgs={count}"

    if t == "agent.llm.response":
        parts = []
        for key, label in [("input_tokens", "in"), ("output_tokens", "out"), ("latency_ms", "ms")]:
            if d.get(key) is not None:
                parts.append(f"{label}={d[key]}")
        return " ".join(parts) or json.dumps(d)[:60]

    if t == "agent.tool.called":
        name = g("tool", "name", "tool_name")
        args = d.get("args") or d.get("arguments") or {}
        keys = list(args.keys())[:4] if isinstance(args, dict) else []
        return f"tool={name} args_keys={keys}"

    if t == "agent.tool.result":
        name = g("tool", "name", "tool_name")
        ok = d.get("ok") if d.get("ok") is not None else (not bool(d.get("error")))
        return f"tool={name} ok={ok}"

    if t in ("agent.job.completed", "agent.job.failed"):
        parts = []
        if d.get("iterations") is not None:
            parts.append(f"iterations={d['iterations']}")
        if d.get("reason"):
            parts.append(f"reason={g('reason')[:40]}")
        return " ".join(parts)

    if t.startswith("coordinator.stage."):
        parts = [f"stage={g('stage', 'stage_name')}"]
        if d.get("error"):
            parts.append(f"error={g('error')[:40]}")
        return " ".join(parts)

    if t.startswith("coordinator.capability."):
        parts = [f"name={g('name', 'capability')}"]
        if d.get("error"):
            parts.append(f"error={g('error')[:40]}")
        return " ".join(parts)

    if t == "coordinator.analyzer.result":
        return f"name={g('name', 'analyzer_name')} signal={g('signal', 'result', short=40)}"

    if t in ("coordinator.job.completed", "coordinator.job.failed"):
        parts = []
        sha = g("bundle_sha", short=8)
        if sha:
            parts.append(f"sha={sha}")
        if d.get("reason"):
            parts.append(f"reason={g('reason')[:40]}")
        return " ".join(parts)

    if t.startswith("orchestrator.task."):
        return f"status={g('state', 'status')}"

    if t == "capability.git.pushed":
        sha = g("sha", "commit_sha", short=8)
        return f"branch={g('branch', 'ref')} sha={sha}"

    return json.dumps(d)[:80]


def _format_event(event: dict, *, color: bool, id_colors: dict[str, str]) -> str:
    ts_raw = event.get("ts", "")
    try:
        dt = datetime.fromisoformat(ts_raw)
        ts_str = dt.strftime("%H:%M:%S.") + f"{dt.microsecond // 1000:03d}"
    except Exception:
        ts_str = (ts_raw[:12] if ts_raw else "??:??:??.???")

    type_ = event.get("type", "unknown")
    layer = type_.split(".")[0] if "." in type_ else ""
    type_colored = _c(f"{type_:<42}", _LAYER_COLOR.get(layer, ""), on=color)

    data = event.get("data") or {}
    task_id = data.get("task_id", "")
    job_id = data.get("job_id", "")

    ids = []
    if task_id:
        ids.append(f"task={_id_str(task_id, id_colors, color=color)}")
    if job_id:
        ids.append(f"job={_id_str(job_id, id_colors, color=color)}")
    ids_str = ("  " + " ".join(ids)) if ids else ""

    summary = _c(_summarize(event), _DIM, on=color)
    return f"{ts_str}  {type_colored}{ids_str}  {summary}"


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
            params: dict = {"limit": 500}
            if first:
                params["since"] = since
            elif cursor:
                params["cursor"] = cursor
            if type_prefix:
                params["type_prefix"] = type_prefix

            resp = client.get("/events", params=params)
            resp.raise_for_status()
            body = resp.json()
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
            print(f"\r[tail] {exc} — retry in {backoff:.0f}s", file=sys.stderr)
            time.sleep(backoff)
            backoff = min(backoff * 2, 10.0)


def tail(args) -> int:
    since = _parse_since(args.since)
    color = sys.stdout.isatty() and not getattr(args, "no_color", False) and not getattr(args, "raw", False)

    layers = set(args.layer) if args.layer else set()
    domains = set(args.domain) if args.domain else set()
    excludes: list[str] = args.exclude or []
    id_colors: dict[str, str] = {}

    with httpx.Client(base_url=args.pasloe_url.rstrip("/"), timeout=10.0) as client:
        try:
            for event in _iter_events(
                client,
                since=since,
                type_prefix=args.type_prefix,
                poll=args.poll,
            ):
                t = event.get("type", "")
                parts = t.split(".")
                ev_layer = parts[0] if parts else ""
                ev_domain = parts[1] if len(parts) > 1 else ""

                if layers and ev_layer not in layers:
                    continue
                if domains and ev_domain not in domains:
                    continue
                if any(t.startswith(ex) for ex in excludes):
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
