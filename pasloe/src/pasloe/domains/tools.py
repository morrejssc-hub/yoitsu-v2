"""detail_tools — domain detail for agent.tool.* events."""

from __future__ import annotations

import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Boolean, ForeignKey, Integer, String, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from pasloe.database import get_session
from pasloe.models import EventRecord
from pasloe.domains import EventDetailBase, EventDomain


class ToolDetail(EventDetailBase):
    __tablename__ = "detail_tools"

    event_id: Mapped[str] = mapped_column(
        ForeignKey("events.id"), primary_key=True
    )
    job_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    tool_name: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    tool_call_id: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, index=True)
    kind: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    success: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    @classmethod
    def from_event(cls, event_id: str, event_type: str, data: dict[str, Any]) -> "ToolDetail":
        state = event_type.rsplit(".", 1)[-1]
        return cls(
            event_id=event_id,
            job_id=data.get("job_id") or None,
            tool_name=data.get("tool_name") or None,
            tool_call_id=data.get("call_id") or data.get("tool_call_id") or None,
            state=state,
            kind=data.get("kind") or None,
            success=data.get("success"),
            duration_ms=data.get("duration_ms"),
        )

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"state": self.state}
        for key in ("job_id", "tool_name", "tool_call_id", "kind", "success", "duration_ms"):
            v = getattr(self, key)
            if v is not None:
                payload[key] = v
        return payload


router = APIRouter(prefix="/tools", tags=["tools"])


@router.get("")
async def list_tool_events(
    job_id: str | None = None,
    tool_name: str | None = None,
    state: str | None = None,
    since: datetime.datetime | None = None,
    until: datetime.datetime | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    q = (
        select(ToolDetail, EventRecord)
        .join(EventRecord, EventRecord.id == ToolDetail.event_id)
        .order_by(EventRecord.ts.desc(), EventRecord.id.desc())
        .limit(limit)
    )
    if job_id:
        q = q.where(ToolDetail.job_id == job_id)
    if tool_name:
        q = q.where(ToolDetail.tool_name == tool_name)
    if state:
        q = q.where(ToolDetail.state == state)
    if since:
        q = q.where(EventRecord.ts >= since)
    if until:
        q = q.where(EventRecord.ts <= until)
    rows = (await db.execute(q)).all()
    return [
        {
            "event_id": ev.id,
            "event_type": ev.type,
            "source_id": ev.source_id,
            "ts": ev.ts.isoformat(),
            **detail.to_payload(),
        }
        for detail, ev in rows
    ]


@router.get("/stats")
async def tool_stats(
    since: datetime.datetime | None = None,
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    from sqlalchemy import func
    q = (
        select(
            ToolDetail.tool_name,
            func.count(),
            func.coalesce(func.sum(func.cast(ToolDetail.success, Integer)), 0),
            func.coalesce(func.avg(ToolDetail.duration_ms), 0.0),
        )
        .where(ToolDetail.state == "result")
    )
    if since:
        q = q.join(EventRecord, EventRecord.id == ToolDetail.event_id).where(
            EventRecord.ts >= since
        )
    q = q.group_by(ToolDetail.tool_name)
    rows = (await db.execute(q)).all()
    stats = {
        (r[0] or "unknown"): {
            "calls": r[1],
            "successes": r[2],
            "avg_duration_ms": float(r[3] or 0.0),
            "by_kind": {},
        }
        for r in rows
    }

    kind_q = (
        select(ToolDetail.tool_name, ToolDetail.kind, func.count())
        .where(ToolDetail.state == "result")
    )
    if since:
        kind_q = kind_q.join(EventRecord, EventRecord.id == ToolDetail.event_id).where(
            EventRecord.ts >= since
        )
    kind_rows = (await db.execute(kind_q.group_by(ToolDetail.tool_name, ToolDetail.kind))).all()
    for tool_name, kind, count in kind_rows:
        bucket = stats.setdefault(
            tool_name or "unknown",
            {
                "calls": 0,
                "successes": 0,
                "avg_duration_ms": 0.0,
                "by_kind": {},
            },
        )
        bucket["by_kind"][kind or "unknown"] = count

    return {"by_tool": stats}


domain = EventDomain(
    model_name="tool",
    detail_model=ToolDetail,
    router=router,
)
