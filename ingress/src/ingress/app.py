"""GitHub webhook ingress service."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from collections import defaultdict, deque
from typing import Deque

import uvicorn
from fastapi import FastAPI, HTTPException, Request, status

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 1_000_000
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_REQUESTS = 60

_rate_limit_buckets: dict[str, Deque[float]] = defaultdict(deque)


def _get_webhook_secret() -> str:
    secret = os.getenv("GITHUB_WEBHOOK_SECRET", "")
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="GITHUB_WEBHOOK_SECRET is not configured",
        )
    return secret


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
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid content-length")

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


def create_app() -> FastAPI:
    app = FastAPI(title="Yoitsu Ingress", version="0.1.0")

    @app.post("/github/webhook", status_code=status.HTTP_202_ACCEPTED)
    async def github_webhook(request: Request) -> dict[str, str]:
        client_host = request.client.host if request.client else "unknown"
        _enforce_rate_limit(client_host)

        body = await request.body()
        _enforce_body_limit(request, body)

        secret = _get_webhook_secret()
        _verify_signature(secret, body, request.headers.get("x-hub-signature-256"))

        event_name = request.headers.get("x-github-event", "unknown")
        logger.info("Accepted GitHub webhook", extra={"event": event_name, "client": client_host})
        return {"status": "accepted", "event": event_name}

    return app


app = create_app()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    uvicorn.run("ingress.app:app", host="0.0.0.0", port=int(os.getenv("PORT", "8090")), reload=False)


if __name__ == "__main__":
    main()
