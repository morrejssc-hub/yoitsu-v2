"""GitHub webhook ingress service."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from collections import defaultdict, deque
from collections.abc import Mapping
from contextlib import asynccontextmanager
from typing import Any, Deque

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request, status

from yoitsu_contracts.events import EventTypes, IngressGithubReceivedData

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 1_000_000
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_REQUESTS = 60
INGRESS_SOURCE_ID = "ingress.github-webhook"
PASLOE_APPEND_TIMEOUT_SECONDS = 10.0

_rate_limit_buckets: dict[str, Deque[float]] = defaultdict(deque)


def _get_webhook_secret() -> str:
    secret = os.getenv("GITHUB_WEBHOOK_SECRET", "")
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="GITHUB_WEBHOOK_SECRET is not configured",
        )
    return secret


def _get_pasloe_url() -> str:
    pasloe_url = os.getenv("PASLOE_URL", "").strip()
    if not pasloe_url:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="PASLOE_URL is not configured",
        )
    return pasloe_url.rstrip("/")


def _verify_signature(secret: str, body: bytes, signature_header: str | None) -> None:
    if not signature_header:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing signature")
    if not signature_header.startswith("sha256="):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature")

    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature_header):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature")


def _enforce_body_limit(request: Request, body: bytes) -> None:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > MAX_BODY_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail="Payload too large",
                )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid content-length") from exc

    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Payload too large",
        )


def _enforce_rate_limit(client_id: str) -> None:
    now = time.monotonic()
    bucket = _rate_limit_buckets[client_id]

    while bucket and now - bucket[0] >= RATE_LIMIT_WINDOW_SECONDS:
        bucket.popleft()

    if len(bucket) >= RATE_LIMIT_REQUESTS:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limit exceeded")

    bucket.append(now)


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    return {}


def _get_pull_request_url(pull_request: Mapping[str, Any]) -> str:
    return str(
        pull_request.get("html_url")
        or pull_request.get("url")
        or ""
    )


def _map_pull_request_closed(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    if payload.get("action") != "closed":
        return None
    pull_request = _as_mapping(payload.get("pull_request"))
    pr_url = _get_pull_request_url(pull_request)
    if not pr_url:
        return None

    head = _as_mapping(pull_request.get("head"))
    return {
        "kind": "pr_merged" if bool(pull_request.get("merged")) else "pr_abandoned",
        "pr_url": pr_url,
        "head_sha": str(head.get("sha") or ""),
    }


def _map_check_suite_completed(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    if payload.get("action") != "completed":
        return None

    check_suite = _as_mapping(payload.get("check_suite"))
    if check_suite.get("conclusion") != "failure":
        return None

    pull_requests = check_suite.get("pull_requests")
    if not isinstance(pull_requests, list) or len(pull_requests) != 1:
        return None

    pull_request = _as_mapping(pull_requests[0])
    pr_url = _get_pull_request_url(pull_request)
    if not pr_url:
        return None

    return {
        "kind": "ci_failed",
        "pr_url": pr_url,
        "head_sha": str(check_suite.get("head_sha") or ""),
        "failure_excerpt": str(check_suite.get("conclusion") or "failure"),
    }


def _map_pull_request_synchronize(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    if payload.get("action") != "synchronize":
        return None

    pull_request = _as_mapping(payload.get("pull_request"))
    if pull_request.get("mergeable") is not False:
        return None

    pr_url = _get_pull_request_url(pull_request)
    if not pr_url:
        return None

    head = _as_mapping(pull_request.get("head"))
    return {
        "kind": "pr_conflict",
        "pr_url": pr_url,
        "head_sha": str(head.get("sha") or ""),
    }


def _map_github_event(event_name: str, payload: Mapping[str, Any], delivery_id: str) -> dict[str, Any] | None:
    if event_name == "pull_request":
        mapped = _map_pull_request_closed(payload)
        if mapped is None:
            mapped = _map_pull_request_synchronize(payload)
    elif event_name == "check_suite":
        mapped = _map_check_suite_completed(payload)
    else:
        return None

    if mapped is None:
        return None

    data = IngressGithubReceivedData(
        **mapped,
        delivery_id=delivery_id,
        github_event=event_name,
    ).model_dump(exclude_none=False)
    return {
        "source_id": INGRESS_SOURCE_ID,
        "type": EventTypes.INGRESS_GITHUB_RECEIVED,
        "data": data,
    }


async def _forward_event_to_pasloe(client: httpx.AsyncClient, event: dict[str, Any]) -> None:
    try:
        response = await client.post(
            "/events",
            json=event,
            timeout=PASLOE_APPEND_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        logger.exception("Pasloe rejected webhook event", extra={"status_code": exc.response.status_code})
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Pasloe rejected forwarded event",
        ) from exc
    except httpx.HTTPError as exc:
        logger.exception("Pasloe forwarding failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Pasloe forwarding failed",
        ) from exc


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pasloe_client = httpx.AsyncClient(base_url=_get_pasloe_url())
    yield
    await app.state.pasloe_client.aclose()


def create_app() -> FastAPI:
    app = FastAPI(title="Yoitsu Ingress", version="0.1.0", lifespan=lifespan)

    @app.post("/github/webhook", status_code=status.HTTP_202_ACCEPTED)
    async def github_webhook(request: Request) -> dict[str, str]:
        client_host = request.client.host if request.client else "unknown"
        _enforce_rate_limit(client_host)

        body = await request.body()
        _enforce_body_limit(request, body)

        secret = _get_webhook_secret()
        _verify_signature(secret, body, request.headers.get("x-hub-signature-256"))

        try:
            payload = _as_mapping(await request.json())
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload") from exc

        event_name = request.headers.get("x-github-event", "unknown")
        delivery_id = request.headers.get("x-github-delivery", "")
        mapped_event = _map_github_event(event_name, payload, delivery_id)
        if mapped_event is None:
            logger.info(
                "Ignored GitHub webhook without supported PR mapping",
                extra={"event": event_name, "delivery_id": delivery_id, "client": client_host},
            )
            return {"status": "ignored", "event": event_name}

        await _forward_event_to_pasloe(request.app.state.pasloe_client, mapped_event)
        logger.info(
            "Forwarded GitHub webhook to Pasloe",
            extra={
                "event": event_name,
                "delivery_id": delivery_id,
                "kind": mapped_event["data"].get("kind", ""),
            },
        )
        return {"status": "forwarded", "event": event_name}

    return app


app = create_app()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    uvicorn.run("ingress.app:app", host="0.0.0.0", port=int(os.getenv("PORT", "8090")), reload=False)


if __name__ == "__main__":
    main()
