"""Pasloe v2 HTTP API routes."""

from __future__ import annotations

import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from pasloe.database import get_session
from pasloe.store import append_event, query_events, upsert_source

router = APIRouter()

SessionDep = Annotated[AsyncSession, Depends(get_session)]


# ---------------------------------------------------------------------------
# Request / Response schemas
# ---------------------------------------------------------------------------

class RegisterSourceRequest(BaseModel):
    source_id: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class AppendRequest(BaseModel):
    source_id: str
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

@router.post("/sources", status_code=201)
async def post_source(body: RegisterSourceRequest, db: SessionDep) -> dict[str, str]:
    await upsert_source(db, source_id=body.source_id, metadata=body.metadata)
    await db.commit()
    return {"source_id": body.source_id}


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

@router.post("/events", response_model=AppendResponse, status_code=201)
async def post_event(body: AppendRequest, db: SessionDep):
    id_, ts = await append_event(
        db,
        source_id=body.source_id,
        type_=body.type,
        data=body.data,
    )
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
