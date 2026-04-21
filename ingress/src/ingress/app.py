from __future__ import annotations

import hashlib
import hmac
import os
import re

import httpx
from fastapi import FastAPI, HTTPException, Request, status

from yoitsu_contracts.events import EventTypes, IngressGithubReceivedData

app = FastAPI(title="Yoitsu Ingress")

_GITHUB_PR_URL_PATTERNS = (
    re.compile(r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pull/(?P<number>\d+)(?:/.*)?$"),
    re.compile(r"^https://api\.github\.com/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pulls/(?P<number>\d+)(?:/.*)?$"),
)


def _normalize_pr_url(pr_url: str) -> str:
    pr_url = pr_url.strip()
    for pattern in _GITHUB_PR_URL_PATTERNS:
        match = pattern.match(pr_url)
        if match:
            return (
                f"https://github.com/{match.group('owner')}/"
                f"{match.group('repo')}/pull/{match.group('number')}"
            )
    return pr_url


def _map_event(event_name: str, payload: dict, delivery_id: str) -> dict | None:
    data = None
    if event_name == "pull_request":
        pr = payload.get("pull_request") or {}
        pr_url = _normalize_pr_url(pr.get("html_url") or pr.get("url") or "")
        head_sha = (pr.get("head") or {}).get("sha") or ""
        if payload.get("action") == "closed" and pr_url:
            data = {"kind": "pr_merged" if pr.get("merged") else "pr_abandoned", "pr_url": pr_url, "head_sha": head_sha}
    elif event_name == "check_suite":
        suite = payload.get("check_suite") or {}
        prs = suite.get("pull_requests") or []
        if payload.get("action") == "completed" and suite.get("conclusion") == "failure" and len(prs) == 1:
            pr_url = _normalize_pr_url(prs[0].get("html_url") or prs[0].get("url") or "")
            if pr_url:
                data = {"kind": "ci_failed", "pr_url": pr_url, "head_sha": suite.get("head_sha") or "", "failure_excerpt": suite.get("conclusion") or "failure"}
    if data is None:
        return None
    return {
        "source_id": "ingress.github-webhook",
        "type": EventTypes.INGRESS_GITHUB_RECEIVED,
        "data": IngressGithubReceivedData(**data, github_event=event_name, delivery_id=delivery_id).model_dump(exclude_none=False),
    }


@app.post("/github/webhook", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(request: Request) -> dict[str, str]:
    body = await request.body()
    secret = os.environ["GITHUB_WEBHOOK_SECRET"]
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, request.headers.get("x-hub-signature-256", "")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature")

    event = _map_event(
        request.headers.get("x-github-event", ""),
        await request.json(),
        request.headers.get("x-github-delivery", ""),
    )
    if event is None:
        return {"status": "ignored"}

    async with httpx.AsyncClient(base_url=os.environ["PASLOE_URL"].rstrip("/")) as client:
        response = await client.post("/events", json=event)
    if response.status_code >= 400:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Pasloe forwarding failed")
    return {"status": "forwarded"}


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8090")))


if __name__ == "__main__":
    main()
