"""detail_tasks — domain detail for *.task.* events."""

from __future__ import annotations

import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import ForeignKey, String, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from pasloe.database import get_session
from pasloe.models import EventRecord
from pasloe.domains import EventDetailBase, EventDomain


class TaskDetail(EventDetailBase):
    __tablename__ = "detail_tasks"

    event_id: Mapped[str] = mapped_column(
        ForeignKey("events.id"), primary_key=True
    )
    task_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    state: Mapped[str] = mapped_column(String, nullable=False, index=True)
    goal: Mapped[str | None] = mapped_column(String, nullable=True)
    bundle: Mapped[str | None] = mapped_column(String, nullable=True)
    summary: Mapped[str | None] = mapped_column(String, nullable=True)
    # Per §2.6: exit_job_id for pending/completed/failed events.
    # Schema managed by create_all() — requires a fresh database (no ALTER TABLE migration).
    exit_job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    default_exit_role: Mapped[str | None] = mapped_column(String, nullable=True)
    # For pending events: reason (exit_failed / exit_result_invalid)
    reason: Mapped[str | None] = mapped_column(String, nullable=True)

    @classmethod
    def from_event(cls, event_id: str, event_type: str, data: dict[str, Any]) -> "TaskDetail":
        state = event_type.rsplit(".", 1)[-1]
        return cls(
            event_id=event_id,
            task_id=str(data.get("task_id") or ""),
            state=state,
            goal=data.get("goal") or None,
            bundle=data.get("bundle") or None,
            summary=data.get("summary") or data.get("error") or None,
            exit_job_id=data.get("exit_job_id") or None,
            default_exit_role=data.get("default_exit_role") or None,
            reason=data.get("reason") or None,  # for pending events
        )

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "task_id": self.task_id,
            "state": self.state,
        }
        for key in ("goal", "bundle", "summary", "exit_job_id", "default_exit_role", "reason"):
            v = getattr(self, key)
            if v:
                payload[key] = v
        return payload


router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("")
async def list_task_events(
    task_id: str | None = None,
    state: str | None = None,
    since: datetime.datetime | None = None,
    until: datetime.datetime | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    q = (
        select(TaskDetail, EventRecord)
        .join(EventRecord, EventRecord.id == TaskDetail.event_id)
        .order_by(EventRecord.ts.desc(), EventRecord.id.desc())
        .limit(limit)
    )
    if task_id:
        q = q.where(TaskDetail.task_id == task_id)
    if state:
        q = q.where(TaskDetail.state == state)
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
    model_name="task",
    detail_model=TaskDetail,
    router=router,
)
