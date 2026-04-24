#!/usr/bin/env python3
"""Minimal Pasloe-compatible JSONL event server for smoke tests.

This is intentionally a smoke harness, not a Pasloe replacement. It implements
the event append/read surface used by Trenni, Coordinator, runner, and
scripts/yoitsu, then persists every event as one JSON object per line.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


TERMINAL_STATES = frozenset({"completed", "failed", "cancelled"})


class JsonlStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)
        self._lock = threading.Lock()
        self._events = self._load()

    def _load(self) -> list[dict]:
        events: list[dict] = []
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict) and event.get("id") and event.get("type"):
                    events.append(event)
        return sorted(events, key=lambda e: (str(e.get("ts") or ""), str(e.get("id") or "")))

    def append(self, *, source_id: str, type_: str, data: dict) -> dict:
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        event = {
            "id": f"{time.time_ns():020d}-{uuid.uuid4().hex[:10]}",
            "type": type_,
            "source_id": source_id,
            "ts": now,
            "data": data,
        }
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
            self._events.append(event)
        return event

    def events(self) -> list[dict]:
        with self._lock:
            return list(self._events)


def _first(params: dict[str, list[str]], key: str, default: str = "") -> str:
    values = params.get(key)
    return values[0] if values else default


def _limit(params: dict[str, list[str]], default: int = 100) -> int:
    try:
        value = int(_first(params, "limit", str(default)))
    except ValueError:
        return default
    return max(1, min(value, 1000))


def _matches_cursor(event: dict, cursor: str) -> bool:
    try:
        cursor_ts, cursor_id = cursor.split("|", 1)
    except ValueError:
        return True
    event_key = (str(event.get("ts") or ""), str(event.get("id") or ""))
    return event_key > (cursor_ts, cursor_id)


def _query_events(store: JsonlStore, params: dict[str, list[str]]) -> dict:
    limit = _limit(params)
    reverse = _first(params, "reverse").lower() == "true"
    type_ = _first(params, "type")
    type_prefix = _first(params, "type_prefix")
    job_id = _first(params, "job_id")
    since = _first(params, "since")
    cursor = _first(params, "cursor")

    rows = store.events()
    if type_:
        rows = [e for e in rows if e.get("type") == type_]
    if type_prefix:
        rows = [e for e in rows if str(e.get("type") or "").startswith(type_prefix)]
    if job_id:
        rows = [e for e in rows if (e.get("data") or {}).get("job_id") == job_id]
    if since:
        rows = [e for e in rows if str(e.get("ts") or "") > since]
    if cursor and not reverse:
        rows = [e for e in rows if _matches_cursor(e, cursor)]

    rows = sorted(rows, key=lambda e: (str(e.get("ts") or ""), str(e.get("id") or "")), reverse=reverse)
    if reverse:
        return {"items": rows[:limit], "cursor": None}

    page = rows[: limit + 1]
    items = page[:limit]
    next_cursor = None
    if len(page) > limit and items:
        last = items[-1]
        next_cursor = f"{last.get('ts')}|{last.get('id')}"
    return {"items": items, "cursor": next_cursor}


def _task_row(event: dict) -> dict | None:
    event_type = str(event.get("type") or "")
    data = event.get("data") or {}
    task_id = data.get("task_id")
    if not task_id:
        return None
    if event_type == "trigger.manual.received":
        state = "received"
    elif ".task." in event_type:
        state = event_type.rsplit(".", 1)[-1]
    else:
        return None

    row = {
        "event_id": event.get("id"),
        "event_type": event_type,
        "source_id": event.get("source_id"),
        "ts": event.get("ts"),
        "task_id": task_id,
        "state": state,
    }
    for key in ("goal", "bundle", "summary", "exit_job_id", "default_exit_role", "reason"):
        value = data.get(key)
        if value:
            row[key] = value
    if data.get("bundle_url") and "bundle" not in row:
        row["bundle"] = data["bundle_url"]
    if data.get("error") and "summary" not in row:
        row["summary"] = data["error"]
    return row


def _job_row(event: dict) -> dict | None:
    event_type = str(event.get("type") or "")
    if ".job." not in event_type:
        return None
    data = event.get("data") or {}
    job_id = data.get("job_id")
    if not job_id:
        return None
    row = {
        "event_id": event.get("id"),
        "event_type": event_type,
        "source_id": event.get("source_id"),
        "ts": event.get("ts"),
        "job_id": job_id,
        "layer": event_type.split(".", 1)[0],
        "state": event_type.rsplit(".", 1)[-1],
    }
    for key in ("task_id", "role", "bundle_sha", "pod_id", "code", "summary", "git_ref"):
        value = data.get(key)
        if value:
            row[key] = value
    if data.get("error") and "summary" not in row:
        row["summary"] = data["error"]
    if data.get("reason") and "summary" not in row:
        row["summary"] = data["reason"]
    return row


def _list_tasks(store: JsonlStore, params: dict[str, list[str]]) -> list[dict]:
    rows = [row for event in store.events() if (row := _task_row(event))]
    task_id = _first(params, "task_id")
    state = _first(params, "state")
    if task_id:
        rows = [r for r in rows if r.get("task_id") == task_id]
    if state:
        rows = [r for r in rows if r.get("state") == state]
    rows = sorted(rows, key=lambda r: (str(r.get("ts") or ""), str(r.get("event_id") or "")), reverse=True)
    return rows[: _limit(params)]


def _list_jobs(store: JsonlStore, params: dict[str, list[str]]) -> list[dict]:
    rows = [row for event in store.events() if (row := _job_row(event))]
    for key in ("job_id", "task_id", "role", "layer", "state"):
        value = _first(params, key)
        if value:
            rows = [r for r in rows if r.get(key) == value]
    rows = sorted(rows, key=lambda r: (str(r.get("ts") or ""), str(r.get("event_id") or "")), reverse=True)
    return rows[: _limit(params)]


def _job_terminal(store: JsonlStore, job_id: str) -> dict:
    rows = _list_jobs(store, {"job_id": [job_id], "limit": ["1000"]})
    states = {(str(r.get("layer") or ""), str(r.get("state") or "")) for r in rows}

    def has(layer: str, state: str) -> bool:
        return (layer, state) in states

    if has("supervisor", "failed"):
        return {"state": "failed", "cause": "supervisor"}
    if has("coordinator", "failed"):
        return {"state": "failed", "cause": "finalize"}
    if has("agent", "failed"):
        return {"state": "failed", "cause": "agent"}
    if has("coordinator", "completed") and has("agent", "completed"):
        return {"state": "completed", "cause": None}
    return {"state": "indeterminate", "cause": None}


def _job_stats(store: JsonlStore, params: dict[str, list[str]]) -> dict:
    rows = _list_jobs(store, {"limit": ["1000"]})
    role = _first(params, "role")
    if role:
        rows = [r for r in rows if r.get("role") == role]
    counts: dict[str, int] = {}
    all_jobs: set[str] = set()
    terminal_jobs: set[str] = set()
    for row in rows:
        state = str(row.get("state") or "")
        counts[state] = counts.get(state, 0) + 1
        job_id = str(row.get("job_id") or "")
        if job_id:
            all_jobs.add(job_id)
            if state in TERMINAL_STATES:
                terminal_jobs.add(job_id)
    return {
        "event_counts_by_state": counts,
        "active_job_count": len(all_jobs - terminal_jobs),
        "terminal_job_count": len(terminal_jobs),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "PasloeJsonl/0.1"

    def _send_json(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        payload = json.loads(raw.decode("utf-8") or "{}")
        return payload if isinstance(payload, dict) else {}

    @property
    def store(self) -> JsonlStore:
        return self.server.store  # type: ignore[attr-defined]

    def do_POST(self) -> None:  # noqa: N802
        try:
            if self.path == "/sources":
                body = self._read_json()
                self._send_json({"source_id": body.get("source_id", "")}, status=201)
                return
            if self.path == "/events":
                body = self._read_json()
                event = self.store.append(
                    source_id=str(body.get("source_id") or "unknown"),
                    type_=str(body.get("type") or ""),
                    data=body.get("data") if isinstance(body.get("data"), dict) else {},
                )
                self._send_json({"id": event["id"], "ts": event["ts"]}, status=201)
                return
            self._send_json({"detail": "not found"}, status=404)
        except Exception as exc:
            self._send_json({"detail": str(exc)}, status=500)

    def do_GET(self) -> None:  # noqa: N802
        try:
            parsed = urlsplit(self.path)
            path = parsed.path
            params = parse_qs(parsed.query)
            if path == "/health":
                self._send_json({"status": "ok"})
            elif path == "/events":
                self._send_json(_query_events(self.store, params))
            elif path == "/tasks":
                self._send_json(_list_tasks(self.store, params))
            elif path == "/jobs":
                self._send_json(_list_jobs(self.store, params))
            elif path == "/jobs/stats":
                self._send_json(_job_stats(self.store, params))
            elif path.startswith("/jobs/") and path.endswith("/terminal"):
                job_id = path.removeprefix("/jobs/").removesuffix("/terminal").strip("/")
                self._send_json(_job_terminal(self.store, job_id))
            else:
                self._send_json({"detail": "not found"}, status=404)
        except Exception as exc:
            self._send_json({"detail": str(exc)}, status=500)

    def log_message(self, fmt: str, *args: object) -> None:
        return


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--path", required=True, type=Path)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.store = JsonlStore(args.path)  # type: ignore[attr-defined]
    print(f"Pasloe JSONL server listening on {args.host}:{args.port}; events={args.path}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
