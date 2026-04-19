"""detail_stages — domain detail for coordinator.stage.* events (event-taxonomy.md §5.6)."""

from __future__ import annotations

import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import ForeignKey, Integer, String, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from pasloe.database import get_session
from pasloe.models import EventRecord
from pasloe.domains import EventDetailBase, EventDomain


class StageDetail(EventDetailBase):
    __tablename__ = "detail_stages"

    event_id: Mapped[str] = mapped_column(
        ForeignKey("events.id"), primary_key=True
    )
    job_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    stage: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    step: Mapped[str] = mapped_column(String, nullable=False, index=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(String, nullable=True)

    @classmethod
    def from_event(cls, event_id: str, event_type: str, data: dict[str, Any]) -> "StageDetail":
        step = event_type.rsplit(".", 1)[-1]
        return cls(
            event_id=event_id,
            job_id=data.get("job_id") or None,
            stage=data.get("stage") or None,
            step=step,
            duration_ms=data.get("duration_ms"),
            error=data.get("error") or None,
        )

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"step": self.step}
        for key in ("job_id", "stage", "duration_ms", "error"):
            v = getattr(self, key)
            if v is not None:
                payload[key] = v
        return payload


router = APIRouter(prefix="/stages", tags=["stages"])


@router.get("")
async def list_stage_events(
    job_id: str | None = None,
    stage: str | None = None,
    step: str | None = None,
    since: datetime.datetime | None = None,
    until: datetime.datetime | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    q = (
        select(StageDetail, EventRecord)
        .join(EventRecord, EventRecord.id == StageDetail.event_id)
        .order_by(EventRecord.ts.desc(), EventRecord.id.desc())
        .limit(limit)
    )
    if job_id:
        q = q.where(StageDetail.job_id == job_id)
    if stage:
        q = q.where(StageDetail.stage == stage)
    if step:
        q = q.where(StageDetail.step == step)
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
    model_name="stage",
    detail_model=StageDetail,
    router=router,
)
