"""detail_capabilities — domain detail for coordinator.capability.* events (event-taxonomy.md §5.6)."""

from __future__ import annotations

import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Boolean, ForeignKey, String, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from pasloe.database import get_session
from pasloe.models import EventRecord
from pasloe.domains import EventDetailBase, EventDomain


class CapabilityDetail(EventDetailBase):
    __tablename__ = "detail_capabilities"

    event_id: Mapped[str] = mapped_column(
        ForeignKey("events.id"), primary_key=True
    )
    job_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    name: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    phase: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, index=True)
    error: Mapped[str | None] = mapped_column(String, nullable=True)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    @classmethod
    def from_event(cls, event_id: str, event_type: str, data: dict[str, Any]) -> "CapabilityDetail":
        step = event_type.rsplit(".", 1)[-1]
        return cls(
            event_id=event_id,
            job_id=data.get("job_id") or None,
            name=data.get("name") or None,
            phase=data.get("phase") or None,
            success=(step == "completed"),
            error=data.get("error") or None,
            details=data.get("details"),
        )

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"success": self.success}
        for key in ("job_id", "name", "phase", "error", "details"):
            v = getattr(self, key)
            if v is not None:
                payload[key] = v
        return payload


router = APIRouter(prefix="/capabilities", tags=["capabilities"])


@router.get("")
async def list_capability_events(
    job_id: str | None = None,
    name: str | None = None,
    phase: str | None = None,
    success: bool | None = None,
    since: datetime.datetime | None = None,
    until: datetime.datetime | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    q = (
        select(CapabilityDetail, EventRecord)
        .join(EventRecord, EventRecord.id == CapabilityDetail.event_id)
        .order_by(EventRecord.ts.desc(), EventRecord.id.desc())
        .limit(limit)
    )
    if job_id:
        q = q.where(CapabilityDetail.job_id == job_id)
    if name:
        q = q.where(CapabilityDetail.name == name)
    if phase:
        q = q.where(CapabilityDetail.phase == phase)
    if success is not None:
        q = q.where(CapabilityDetail.success == success)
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


domain = EventDomain(
    model_name="capability",
    detail_model=CapabilityDetail,
    router=router,
)
