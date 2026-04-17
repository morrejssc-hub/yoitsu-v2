"""Pasloe v2 HTTP API routes."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from pasloe.database import get_session
from pasloe.store import (
    append_event,
    append_trace,
    count_records,
    query_events,
    query_traces,
)

router = APIRouter()

SessionDep = Annotated[AsyncSession, Depends(get_session)]


# ---------------------------------------------------------------------------
# Request / Response schemas
# ---------------------------------------------------------------------------

class AppendRequest(BaseModel):
    source_id: str
    type: str
    job_id: str = ""
    data: dict[str, Any] = {}


class AppendResponse(BaseModel):
    id: str
    ts: str


class QueryResponse(BaseModel):
    items: list[dict[str, Any]]
    cursor: str | None = None


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

@router.post("/events", response_model=AppendResponse, status_code=201)
async def post_event(body: AppendRequest, db: SessionDep):
    id_, ts = await append_event(
        db,
        source_id=body.source_id,
        type_=body.type,
        job_id=body.job_id or None,
        data=body.data,
    )
    await db.commit()
    return AppendResponse(id=id_, ts=ts.isoformat())


@router.get("/events", response_model=QueryResponse)
async def get_events(
    db: SessionDep,
    job_id: str | None = Query(None),
    type: str | None = Query(None),
    type_prefix: str | None = Query(None),
    since: str | None = Query(None),
    cursor: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
):
    items, next_cursor = await query_events(
        db,
        job_id=job_id,
        type_=type,
        type_prefix=type_prefix,
        since=since,
        cursor=cursor,
        limit=limit,
    )
    return QueryResponse(items=items, cursor=next_cursor)


# ---------------------------------------------------------------------------
# Traces
# ---------------------------------------------------------------------------

@router.post("/traces", response_model=AppendResponse, status_code=201)
async def post_trace(body: AppendRequest, db: SessionDep):
    id_, ts = await append_trace(
        db,
        source_id=body.source_id,
        type_=body.type,
        job_id=body.job_id,
        data=body.data,
    )
    await db.commit()
    return AppendResponse(id=id_, ts=ts.isoformat())


@router.get("/traces", response_model=QueryResponse)
async def get_traces(
    db: SessionDep,
    job_id: str | None = Query(None),
    type: str | None = Query(None),
    type_prefix: str | None = Query(None),
    since: str | None = Query(None),
    cursor: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
):
    items, next_cursor = await query_traces(
        db,
        job_id=job_id,
        type_=type,
        type_prefix=type_prefix,
        since=since,
        cursor=cursor,
        limit=limit,
    )
    return QueryResponse(items=items, cursor=next_cursor)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@router.get("/health")
async def health(db: SessionDep):
    counts = await count_records(db)
    return {"status": "ok", **counts}
