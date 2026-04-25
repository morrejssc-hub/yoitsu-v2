"""Pasloe v2 HTTP API routes."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pasloe.auth import bearer_token, event_type_allowed, hash_push_key, new_push_key
from pasloe.database import get_session
from pasloe.models import SourceRecord
from pasloe.settings import Settings
from pasloe.store import (
    append_event,
    find_event_by_delivery,
    get_source_by_push_key_hash,
    query_events,
    upsert_source,
)

router = APIRouter()

SessionDep = Annotated[AsyncSession, Depends(get_session)]


# ---------------------------------------------------------------------------
# Request / Response schemas
# ---------------------------------------------------------------------------

class RegisterSourceRequest(BaseModel):
    source_id: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    allowed_event_types: list[str] = Field(default_factory=list)
    allowed_type_prefixes: list[str] = Field(default_factory=list)
    enabled: bool = True


class AppendRequest(BaseModel):
    type: str
    data: dict[str, Any] = Field(default_factory=dict)


class AppendResponse(BaseModel):
    id: str
    ts: str


class QueryResponse(BaseModel):
    items: list[dict[str, Any]]
    cursor: str | None = None


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

def _settings() -> Settings:
    return Settings()


def _require_registration_key(authorization: str | None) -> None:
    settings = _settings()
    expected = settings.source_registration_key
    if not expected:
        raise HTTPException(status_code=503, detail="source registration is not configured")
    token = bearer_token(authorization)
    if token is None or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="invalid registration key")


async def _authenticate_source(
    db: SessionDep,
    authorization: str | None,
) -> SourceRecord:
    token = bearer_token(authorization)
    if token is None:
        raise HTTPException(status_code=401, detail="missing source push key")
    try:
        push_key_hash = hash_push_key(token, _settings())
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    source = await get_source_by_push_key_hash(db, push_key_hash)
    if source is None:
        raise HTTPException(status_code=401, detail="invalid source push key")
    if not source.enabled:
        raise HTTPException(status_code=403, detail="source is disabled")
    return source


def _require_allowed(source: SourceRecord, event_type: str) -> None:
    if not event_type_allowed(source, event_type):
        raise HTTPException(status_code=403, detail="event type is not allowed for source")


@router.post("/sources", status_code=201)
async def post_source(
    body: RegisterSourceRequest,
    db: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, str]:
    _require_registration_key(authorization)
    push_key = new_push_key()
    try:
        push_key_hash = hash_push_key(push_key, _settings())
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    await upsert_source(
        db,
        source_id=body.source_id,
        metadata=body.metadata,
        push_key_hash=push_key_hash,
        allowed_event_types=body.allowed_event_types,
        allowed_type_prefixes=body.allowed_type_prefixes,
        enabled=body.enabled,
    )
    await db.commit()
    return {"source_id": body.source_id, "push_key": push_key}


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

@router.post("/events", response_model=AppendResponse, status_code=201)
async def post_event(
    body: AppendRequest,
    db: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
):
    source = await _authenticate_source(db, authorization)
    _require_allowed(source, body.type)
    try:
        id_, ts = await append_event(
            db,
            source_id=source.id,
            type_=body.type,
            data=body.data,
        )
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    await db.commit()
    return AppendResponse(id=id_, ts=ts.isoformat())


_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")


@router.post("/webhooks/github/{source_id}", response_model=AppendResponse | dict[str, str])
async def post_github_webhook(
    source_id: str,
    request: Request,
    db: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
    x_hub_signature_256: Annotated[str | None, Header()] = None,
    x_github_event: Annotated[str | None, Header()] = None,
    x_github_delivery: Annotated[str | None, Header()] = None,
):
    source = await _authenticate_source(db, authorization)
    if source.id != source_id:
        raise HTTPException(status_code=403, detail="source key does not match webhook source")
    metadata = source.metadata_ if isinstance(source.metadata_, dict) else {}
    if metadata.get("kind") != "github_webhook":
        raise HTTPException(status_code=403, detail="source is not a GitHub webhook")
    # Stored in source metadata for the MVP. Any future source-read API must redact it.
    secret = str(metadata.get("github_secret") or "")
    if not secret:
        raise HTTPException(status_code=403, detail="source has no GitHub secret")

    raw_body = await request.body()
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not x_hub_signature_256 or not hmac.compare_digest(x_hub_signature_256, expected):
        raise HTTPException(status_code=401, detail="invalid GitHub signature")

    payload = await request.json()
    if x_github_event != "pull_request" or payload.get("action") != "closed":
        return {"status": "ignored"}
    pr = payload.get("pull_request") or {}
    if not pr.get("merged"):
        return {"status": "ignored"}
    base = pr.get("base") or {}
    repo = ((base.get("repo") or {}).get("full_name")) or ((payload.get("repository") or {}).get("full_name"))
    allowed_repo = metadata.get("allowed_repo")
    if allowed_repo and repo != allowed_repo:
        return {"status": "ignored"}
    base_branch = str(metadata.get("base_branch") or "main")
    if base.get("ref") != base_branch:
        return {"status": "ignored"}

    head = pr.get("head") or {}
    child_sha = str(pr.get("merge_commit_sha") or head.get("sha") or "")
    if not _SHA_RE.match(child_sha):
        raise HTTPException(status_code=422, detail="GitHub merge payload must include a 40 character child SHA")

    event_type = "evolution.candidate.produced"
    _require_allowed(source, event_type)
    delivery_id = x_github_delivery or ""
    if delivery_id:
        existing = await find_event_by_delivery(
            db,
            source_id=source.id,
            type_=event_type,
            delivery_id=delivery_id,
        )
        if existing is not None:
            return AppendResponse(id=existing.id, ts=existing.ts.isoformat())

    data = {
        "child_sha": child_sha.lower(),
        "pr_url": pr.get("html_url") or pr.get("url") or "",
        "delivery_id": delivery_id,
        "producer_role": metadata.get("producer_role", ""),
        "producer_job_id": metadata.get("producer_job_id", ""),
        "merge_method": "github_pull_request",
    }
    id_, ts = await append_event(db, source_id=source.id, type_=event_type, data=data)
    await db.commit()
    return AppendResponse(id=id_, ts=ts.isoformat())


@router.get("/events", response_model=QueryResponse)
async def get_events(
    db: SessionDep,
    type: str | None = Query(None),
    type_prefix: str | None = Query(None),
    job_id: str | None = Query(None),
    since: datetime.datetime | None = Query(None),
    cursor: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    reverse: bool = Query(False),
):
    if cursor is not None and not reverse:
        try:
            from pasloe.store import _decode_cursor
            _decode_cursor(cursor)
        except (ValueError, AttributeError):
            raise HTTPException(status_code=422, detail="Invalid cursor format")
    items, next_cursor = await query_events(
        db,
        type_=type,
        type_prefix=type_prefix,
        job_id=job_id,
        since=since,
        cursor=cursor,
        limit=limit,
        reverse=reverse,
    )
    return QueryResponse(items=items, cursor=next_cursor)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
