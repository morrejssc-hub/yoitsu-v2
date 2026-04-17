"""Pasloe store: append and query functions."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from pasloe.models import EventRecord, TraceRecord


def _new_id() -> str:
    return str(ULID())


def _encode_cursor(ts: Any, id_: str) -> str:
    return f"{ts.isoformat()}|{id_}"


def _decode_cursor(cursor: str) -> tuple[str, str]:
    ts_str, id_ = cursor.split("|", 1)
    return ts_str, id_


# ---------------------------------------------------------------------------
# Append
# ---------------------------------------------------------------------------

async def append_event(
    db: AsyncSession,
    *,
    source_id: str,
    type_: str,
    job_id: str | None,
    data: dict,
) -> tuple[str, Any]:
    """Insert one event. Returns (id, ts)."""
    record = EventRecord(
        id=_new_id(),
        type=type_,
        source_id=source_id,
        job_id=job_id or None,
        data=data,
    )
    db.add(record)
    await db.flush()
    await db.refresh(record)
    return record.id, record.ts


async def append_trace(
    db: AsyncSession,
    *,
    source_id: str,
    type_: str,
    job_id: str,
    data: dict,
) -> tuple[str, Any]:
    """Insert one trace. Returns (id, ts)."""
    record = TraceRecord(
        id=_new_id(),
        type=type_,
        source_id=source_id,
        job_id=job_id,
        data=data,
    )
    db.add(record)
    await db.flush()
    await db.refresh(record)
    return record.id, record.ts


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------

def _apply_filters(stmt, model, *, job_id, type_, type_prefix, since):
    if job_id:
        stmt = stmt.where(model.job_id == job_id)
    if type_:
        stmt = stmt.where(model.type == type_)
    if type_prefix:
        stmt = stmt.where(model.type.like(f"{type_prefix}%"))
    if since:
        stmt = stmt.where(model.ts > since)
    return stmt


def _apply_cursor(stmt, model, cursor: str | None):
    if not cursor:
        return stmt
    ts_str, id_ = _decode_cursor(cursor)
    stmt = stmt.where(
        (model.ts > text(f"'{ts_str}'::timestamptz"))
        | ((model.ts == text(f"'{ts_str}'::timestamptz")) & (model.id > id_))
    )
    return stmt


def _record_to_dict(r: EventRecord | TraceRecord) -> dict:
    return {
        "id": r.id,
        "type": r.type,
        "source_id": r.source_id,
        "job_id": r.job_id,
        "ts": r.ts.isoformat() if r.ts else None,
        "data": r.data,
    }


async def query_events(
    db: AsyncSession,
    *,
    job_id: str | None = None,
    type_: str | None = None,
    type_prefix: str | None = None,
    since: str | None = None,
    cursor: str | None = None,
    limit: int = 100,
) -> tuple[list[dict], str | None]:
    stmt = select(EventRecord).order_by(EventRecord.ts, EventRecord.id).limit(limit + 1)
    stmt = _apply_filters(stmt, EventRecord, job_id=job_id, type_=type_, type_prefix=type_prefix, since=since)
    stmt = _apply_cursor(stmt, EventRecord, cursor)
    result = await db.execute(stmt)
    rows = list(result.scalars())

    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = _encode_cursor(rows[-1].ts, rows[-1].id) if (rows and has_more) else None
    return [_record_to_dict(r) for r in rows], next_cursor


async def query_traces(
    db: AsyncSession,
    *,
    job_id: str | None = None,
    type_: str | None = None,
    type_prefix: str | None = None,
    since: str | None = None,
    cursor: str | None = None,
    limit: int = 100,
) -> tuple[list[dict], str | None]:
    stmt = select(TraceRecord).order_by(TraceRecord.ts, TraceRecord.id).limit(limit + 1)
    stmt = _apply_filters(stmt, TraceRecord, job_id=job_id, type_=type_, type_prefix=type_prefix, since=since)
    stmt = _apply_cursor(stmt, TraceRecord, cursor)
    result = await db.execute(stmt)
    rows = list(result.scalars())

    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = _encode_cursor(rows[-1].ts, rows[-1].id) if (rows and has_more) else None
    return [_record_to_dict(r) for r in rows], next_cursor


async def count_records(db: AsyncSession) -> dict[str, int]:
    ec = (await db.execute(select(func.count()).select_from(EventRecord))).scalar_one()
    tc = (await db.execute(select(func.count()).select_from(TraceRecord))).scalar_one()
    return {"event_count": ec, "trace_count": tc}
