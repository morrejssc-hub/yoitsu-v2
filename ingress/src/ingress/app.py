from __future__ import annotations

import hashlib
import hmac
import os

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request, status

from yoitsu_contracts.events import EventTypes, IngressGithubReceivedData

INGRESS_SOURCE_ID = "ingress.github-webhook"

app = FastAPI(title="Yoitsu Ingress")


def _mapped_event(event_name: str, payload: dict, delivery_id: str) -> dict | None:
    data = None
    if event_name == "pull_request":
        pr = payload.get("pull_request") or {}
        pr_url = pr.get("html_url") or pr.get("url") or ""
        if not pr_url:
            return None
        if payload.get("action") == "closed":
            head = pr.get("head") or {}
            data = {
                "kind": "pr_merged" if pr.get("merged") else "pr_abandoned",
                "pr_url": pr_url,
                "head_sha": head.get("sha") or "",
            }
        elif payload.get("action") == "synchronize" and pr.get("mergeable") is False:
            head = pr.get("head") or {}
            data = {"kind": "pr_conflict", "pr_url": pr_url, "head_sha": head.get("sha") or ""}
    elif event_name == "check_suite":
        suite = payload.get("check_suite") or {}
        prs = suite.get("pull_requests") or []
        if payload.get("action") == "completed" and suite.get("conclusion") == "failure" and len(prs) == 1:
            pr_url = prs[0].get("html_url") or prs[0].get("url") or ""
            if pr_url:
                data = {
                    "kind": "ci_failed",
                    "pr_url": pr_url,
                    "head_sha": suite.get("head_sha") or "",
                    "failure_excerpt": suite.get("conclusion") or "failure",
                }
    if not data:
        return None
    return {
        "source_id": INGRESS_SOURCE_ID,
        "type": EventTypes.INGRESS_GITHUB_RECEIVED,
        "data": IngressGithubReceivedData(
            **data, delivery_id=delivery_id, github_event=event_name
        ).model_dump(exclude_none=False),
    }


@app.post("/github/webhook", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(request: Request) -> dict[str, str]:
    body = await request.body()
    secret = os.environ["GITHUB_WEBHOOK_SECRET"]
    signature = request.headers.get("x-hub-signature-256", "")
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature")

    payload = await request.json()
    event = _mapped_event(
        request.headers.get("x-github-event", ""),
        payload,
        request.headers.get("x-github-delivery", ""),
    )
    if event is None:
        return {"status": "ignored"}

    async with httpx.AsyncClient(base_url=os.environ["PASLOE_URL"].rstrip("/")) as client:
        response = await client.post("/events", json=event)
        response.raise_for_status()
    return {"status": "forwarded"}


def main() -> None:
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8090")))


if __name__ == "__main__":
    main()
