"""Pasloe store: persist and query functions for the v1 domain-table schema."""

from __future__ import annotations

import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from pasloe.models import EventRecord, IngressRecord, SourceRecord


_UNSET = object()


def _new_id() -> str:
    return str(ULID())


def _encode_cursor(ts: Any, id_: str) -> str:
    return f"{ts.isoformat()}|{id_}"


def _decode_cursor(cursor: str) -> tuple[datetime.datetime, str]:
    """Parse cursor. Raises ValueError on bad format — caller must handle."""
    ts_str, id_ = cursor.split("|", 1)
    return datetime.datetime.fromisoformat(ts_str), id_


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

async def upsert_source(
    db: AsyncSession,
    *,
    source_id: str,
    metadata: dict | None = None,
    push_key_hash: str | None | object = _UNSET,
    allowed_event_types: list[str] | object = _UNSET,
    allowed_type_prefixes: list[str] | object = _UNSET,
    enabled: bool | object = _UNSET,
) -> None:
    now = datetime.datetime.now(datetime.timezone.utc)
    insert_push_key_hash = None if push_key_hash is _UNSET else push_key_hash
    insert_allowed_event_types = [] if allowed_event_types is _UNSET else allowed_event_types
    insert_allowed_type_prefixes = [] if allowed_type_prefixes is _UNSET else allowed_type_prefixes
    insert_enabled = True if enabled is _UNSET else enabled
    values = {
        "id": source_id,
        "metadata_": metadata or {},
        "push_key_hash": insert_push_key_hash,
        "enabled": insert_enabled,
        "allowed_event_types": insert_allowed_event_types,
        "allowed_type_prefixes": insert_allowed_type_prefixes,
        "updated_at": now,
    }
    update_values = {
        SourceRecord.metadata_: metadata or {},
        SourceRecord.updated_at: now,
    }
    if push_key_hash is not _UNSET:
        update_values[SourceRecord.push_key_hash] = push_key_hash
    if enabled is not _UNSET:
        update_values[SourceRecord.enabled] = enabled
    if allowed_event_types is not _UNSET:
        update_values[SourceRecord.allowed_event_types] = allowed_event_types
    if allowed_type_prefixes is not _UNSET:
        update_values[SourceRecord.allowed_type_prefixes] = allowed_type_prefixes

    stmt = (
        pg_insert(SourceRecord)
        .values(**values)
        .on_conflict_do_update(
            index_elements=[SourceRecord.id],
            set_=update_values,
        )
    )
    await db.execute(stmt)


async def get_source(db: AsyncSession, source_id: str) -> SourceRecord | None:
    return await db.get(SourceRecord, source_id)


async def get_source_by_push_key_hash(
    db: AsyncSession,
    push_key_hash: str,
) -> SourceRecord | None:
    result = await db.execute(
        select(SourceRecord).where(SourceRecord.push_key_hash == push_key_hash)
    )
    return result.scalar_one_or_none()


async def find_event_by_delivery(
    db: AsyncSession,
    *,
    source_id: str,
    type_: str,
    delivery_id: str,
) -> EventRecord | None:
    result = await db.execute(
        select(EventRecord)
        .where(EventRecord.source_id == source_id)
        .where(EventRecord.type == type_)
        .where(EventRecord.data["delivery_id"].as_string() == delivery_id)
        .limit(1)
    )
    return result.scalar_one_or_none()


# ---------------------------------------------------------------------------
# Direct event append (synchronous path)
# ---------------------------------------------------------------------------

async def append_event(
    db: AsyncSession,
    *,
    source_id: str,
    type_: str,
    data: dict,
) -> tuple[str, datetime.datetime]:
    """Insert one event + optional domain detail in one flush. Returns (id, ts)."""
    source = await get_source(db, source_id)
    if source is None:
        raise ValueError(f"source is not registered: {source_id}")

    event_id = _new_id()
    record = EventRecord(
        id=event_id,
        source_id=source_id,
        type=type_,
        data=data,
    )
    db.add(record)
    await db.flush()
    await db.refresh(record)

    _route_to_detail(db, event_id, type_, data)

    return record.id, record.ts


def _route_to_detail(db: AsyncSession, event_id: str, event_type: str, data: dict) -> None:
    from pasloe.domains import discover_domains, domain_from_event_type
    domains = discover_domains()
    # coordinator.analyzer.* events route to the observation domain
    if event_type.startswith("coordinator.analyzer."):
        domain_name = "observation"
    else:
        domain_name = domain_from_event_type(event_type)
    if domain_name is None:
        return
    domain = domains.get(domain_name)
    if domain is None:
        return
    detail = domain.detail_model.from_event(event_id, event_type, data)
    db.add(detail)


# ---------------------------------------------------------------------------
# Query
# ---------------------------------------------------------------------------

async def query_events(
    db: AsyncSession,
    *,
    type_: str | None = None,
    type_prefix: str | None = None,
    job_id: str | None = None,
    since: datetime.datetime | None = None,
    cursor: str | None = None,
    limit: int = 100,
    reverse: bool = False,
) -> tuple[list[dict], str | None]:
    if reverse:
        stmt = (
            select(EventRecord)
            .order_by(EventRecord.ts.desc(), EventRecord.id.desc())
            .limit(limit)
        )
    else:
        stmt = (
            select(EventRecord)
            .order_by(EventRecord.ts, EventRecord.id)
            .limit(limit + 1)
        )
    if type_:
        stmt = stmt.where(EventRecord.type == type_)
    if type_prefix:
        stmt = stmt.where(EventRecord.type.like(f"{type_prefix}%"))
    if job_id:
        stmt = stmt.where(EventRecord.data["job_id"].as_string() == job_id)
    if since:
        stmt = stmt.where(EventRecord.ts > since)
    if cursor and not reverse:
        cursor_ts, cursor_id = _decode_cursor(cursor)
        stmt = stmt.where(
            (EventRecord.ts > cursor_ts)
            | ((EventRecord.ts == cursor_ts) & (EventRecord.id > cursor_id))
        )
    result = await db.execute(stmt)
    rows = list(result.scalars())

    if reverse:
        return [_record_to_dict(r) for r in rows], None

    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = _encode_cursor(rows[-1].ts, rows[-1].id) if (rows and has_more) else None
    return [_record_to_dict(r) for r in rows], next_cursor


def _record_to_dict(r: EventRecord) -> dict:
    return {
        "id": r.id,
        "type": r.type,
        "source_id": r.source_id,
        "ts": r.ts.isoformat() if r.ts else None,
        "data": r.data,
    }


# ---------------------------------------------------------------------------
# Ingress ops (two-stage path for external sources)
# ---------------------------------------------------------------------------

async def accept_ingress(
    db: AsyncSession,
    *,
    source_id: str,
    type_: str,
    data: dict,
    idempotency_key: str | None = None,
) -> str:
    """Write to ingress_events buffer. Returns ingress id."""
    await upsert_source(db, source_id=source_id)
    record = IngressRecord(
        id=_new_id(),
        source_id=source_id,
        type=type_,
        data=data,
        idempotency_key=idempotency_key or None,
    )
    db.add(record)
    await db.flush()
    return record.id


async def lease_and_fetch_ingress(
    db: AsyncSession,
    *,
    worker_id: str,
    batch_size: int = 50,
    lease_seconds: int = 30,
) -> list[IngressRecord]:
    """Claim a batch of pending ingress items. Returns leased rows."""
    now = datetime.datetime.now(datetime.timezone.utc)
    deadline = now + datetime.timedelta(seconds=lease_seconds)

    stmt = (
        select(IngressRecord)
        .where(IngressRecord.status == "accepted")
        .where(IngressRecord.next_attempt_at <= now)
        .where(
            (IngressRecord.lease_until == None)  # noqa: E711
            | (IngressRecord.lease_until <= now)
        )
        .order_by(IngressRecord.next_attempt_at)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    result = await db.execute(stmt)
    rows = list(result.scalars())
    for row in rows:
        row.lease_owner = worker_id
        row.lease_until = deadline
        row.attempts = (row.attempts or 0) + 1
    if rows:
        await db.flush()
    return rows


async def promote_ingress_item(
    db: AsyncSession,
    ingress: IngressRecord,
) -> str:
    """Commit one ingress row → events + detail. Returns event id."""
    event_id, _ = await append_event(
        db,
        source_id=ingress.source_id,
        type_=ingress.type,
        data=ingress.data,
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    ingress.status = "committed"
    ingress.committed_at = now
    ingress.lease_owner = None
    ingress.lease_until = None
    return event_id


async def fail_ingress_item(
    db: AsyncSession,
    ingress: IngressRecord,
    error: str,
    retry_delay_seconds: int = 60,
) -> None:
    now = datetime.datetime.now(datetime.timezone.utc)
    ingress.status = "failed" if (ingress.attempts or 0) >= 5 else "accepted"
    ingress.last_error = error[:2048]
    ingress.next_attempt_at = now + datetime.timedelta(seconds=retry_delay_seconds)
    ingress.lease_owner = None
    ingress.lease_until = None
