from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from trenni.state import project_evolution
from yoitsu_contracts.events import (
    EventTypes,
    EvolutionBaselineAcceptedData,
    EvolutionCandidateRejectedData,
    event_data,
)


class Pasloe:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def append_event(self, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps({
            "type": event_type,
            "data": data,
        }).encode()
        request = Request(
            f"{self.base_url}/events",
            data=payload,
            headers=self._headers(),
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

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        push_key = os.environ.get("PASLOE_PUSH_KEY", "")
        if push_key:
            headers["Authorization"] = f"Bearer {push_key}"
        return headers


def fetch_evolution_events(client: Pasloe) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        body = client.get("/events", type_prefix="evolution.", cursor=cursor, limit=500)
        events.extend(body.get("items") or [])
        cursor = body.get("cursor")
        if not cursor:
            return events


def export_projection(client: Pasloe, *, log_path: Path, baseline_path: Path) -> None:
    events = fetch_evolution_events(client)
    state = project_evolution(events)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.parent.mkdir(parents=True, exist_ok=True)

    with log_path.open("w", encoding="utf-8") as f:
        for event in events:
            row = {
                "timestamp": event.get("ts"),
                "event": event.get("type"),
                "mode": "pasloe_projection_export",
                **(event.get("data") or {}),
            }
            f.write(json.dumps(row, sort_keys=True) + "\n")

    baseline_path.write_text(
        json.dumps({
            "mode": "pasloe_projection_export",
            "exported_at": dt.datetime.now(dt.UTC).isoformat(),
            "accepted_baseline_sha": state.accepted_baseline_sha,
            "latest_candidate_sha": state.latest_candidate_sha,
            "recommended_audit_candidate_sha": state.recommended_audit_candidate_sha,
            "last_audit": state.last_audit.__dict__ if state.last_audit else None,
        }, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Operate Yoitsu evolution audit facts")
    parser.add_argument("--pasloe-url", default="http://127.0.0.1:8080")
    sub = parser.add_subparsers(dest="command", required=True)

    accept = sub.add_parser("accept-baseline")
    accept.add_argument("--bundle-sha", required=True)
    accept.add_argument("--prior-baseline-sha")
    accept.add_argument("--audit-report-path")
    accept.add_argument("--decided-by", required=True)

    reject = sub.add_parser("reject-candidate")
    reject.add_argument("--candidate-sha", required=True)
    reject.add_argument("--reason", required=True)
    reject.add_argument("--decided-by", required=True)
    reject.add_argument("--audit-task-id")

    export = sub.add_parser("export")
    export.add_argument("--log-path", default="docs/reports/evolution-log.jsonl")
    export.add_argument("--baseline-path", default="docs/reports/last-audited-baseline.json")

    args = parser.parse_args(argv)
    client = Pasloe(args.pasloe_url)

    if args.command == "accept-baseline":
        payload = event_data(EvolutionBaselineAcceptedData(
            bundle_sha=args.bundle_sha,
            prior_baseline_sha=args.prior_baseline_sha,
            audit_report_path=args.audit_report_path,
            decided_by=args.decided_by,
        ))
        event = client.append_event(EventTypes.EVOLUTION_BASELINE_ACCEPTED, payload)
        print(event.get("id", ""))
        return 0

    if args.command == "reject-candidate":
        payload = event_data(EvolutionCandidateRejectedData(
            candidate_sha=args.candidate_sha,
            reason=args.reason,
            decided_by=args.decided_by,
            audit_task_id=args.audit_task_id,
        ))
        event = client.append_event(EventTypes.EVOLUTION_CANDIDATE_REJECTED, payload)
        print(event.get("id", ""))
        return 0

    export_projection(
        client,
        log_path=Path(args.log_path),
        baseline_path=Path(args.baseline_path),
    )
    print(f"wrote {args.log_path}")
    print(f"wrote {args.baseline_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
