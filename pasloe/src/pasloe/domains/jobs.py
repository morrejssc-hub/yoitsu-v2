"""detail_jobs — domain detail for *.job.* events.

Covers all layers: agent.job.*, supervisor.job.*, coordinator.job.*
State = last segment of event type (started, completed, failed, launched, …).
"""

from __future__ import annotations

import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import ForeignKey, String, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from pasloe.database import get_session
from pasloe.models import EventRecord
from pasloe.domains import EventDetailBase, EventDomain

TERMINAL_STATES = frozenset({"completed", "failed", "cancelled"})


class JobDetail(EventDetailBase):
    __tablename__ = "detail_jobs"

    event_id: Mapped[str] = mapped_column(
        ForeignKey("events.id"), primary_key=True
    )
    job_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    task_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    layer: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    state: Mapped[str] = mapped_column(String, nullable=False, index=True)
    role: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    bundle_sha: Mapped[str | None] = mapped_column(String, nullable=True)
    pod_id: Mapped[str | None] = mapped_column(String, nullable=True)
    code: Mapped[str | None] = mapped_column(String, nullable=True)
    summary: Mapped[str | None] = mapped_column(String, nullable=True)
    git_ref: Mapped[str | None] = mapped_column(String, nullable=True)

    @classmethod
    def from_event(cls, event_id: str, event_type: str, data: dict[str, Any]) -> "JobDetail":
        parts = event_type.split(".", 2)
        layer = parts[0] if len(parts) >= 1 else None
        state = parts[-1]
        summary = (
            data.get("summary")
            or data.get("error")
            or data.get("reason")
            or None
        )
        return cls(
            event_id=event_id,
            job_id=str(data.get("job_id") or ""),
            task_id=data.get("task_id") or None,
            layer=layer,
            state=state,
            role=data.get("role") or None,
            bundle_sha=data.get("bundle_sha") or None,
            pod_id=data.get("pod_id") or None,
            code=data.get("code") or None,
            summary=summary,
            git_ref=data.get("git_ref") or None,
        )

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "job_id": self.job_id,
            "layer": self.layer,
            "state": self.state,
        }
        for key in ("task_id", "role", "bundle_sha", "pod_id", "code", "summary", "git_ref"):
            v = getattr(self, key)
            if v:
                payload[key] = v
        return payload


router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("")
async def list_job_events(
    job_id: str | None = None,
    task_id: str | None = None,
    role: str | None = None,
    layer: str | None = None,
    state: str | None = None,
    since: datetime.datetime | None = None,
    until: datetime.datetime | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    q = (
        select(JobDetail, EventRecord)
        .join(EventRecord, EventRecord.id == JobDetail.event_id)
        .order_by(EventRecord.ts.desc(), EventRecord.id.desc())
        .limit(limit)
    )
    if job_id:
        q = q.where(JobDetail.job_id == job_id)
    if task_id:
        q = q.where(JobDetail.task_id == task_id)
    if role:
        q = q.where(JobDetail.role == role)
    if layer:
        q = q.where(JobDetail.layer == layer)
    if state:
        q = q.where(JobDetail.state == state)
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
async def job_stats(
    since: datetime.datetime | None = None,
    role: str | None = None,
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    base_q = select(JobDetail)
    if since is not None:
        base_q = base_q.join(EventRecord, EventRecord.id == JobDetail.event_id).where(
            EventRecord.ts >= since
        )
    if role:
        base_q = base_q.where(JobDetail.role == role)

    by_state_rows = (
        await db.execute(
            select(JobDetail.state, func.count())
            .select_from(base_q.subquery())
            .group_by(JobDetail.state)
        )
    ).all()
    events_by_state = {r[0]: r[1] for r in by_state_rows}

    all_jobs = {
        r[0]
        for r in (
            await db.execute(
                select(JobDetail.job_id).select_from(base_q.subquery()).distinct()
            )
        ).all()
    }
    terminal_jobs = {
        r[0]
        for r in (
            await db.execute(
                select(JobDetail.job_id)
                .select_from(base_q.subquery())
                .where(JobDetail.state.in_(TERMINAL_STATES))
                .distinct()
            )
        ).all()
    }

    return {
        "event_counts_by_state": events_by_state,
        "active_job_count": len(all_jobs - terminal_jobs),
        "terminal_job_count": len(terminal_jobs),
    }


@router.get("/{job_id}/terminal")
async def get_job_terminal(
    job_id: str,
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """3-layer terminal state synthesis for a job.

    Returns {state: completed|failed|indeterminate, cause: supervisor|finalize|agent|null}.
    """
    q = select(JobDetail.state, JobDetail.layer).where(JobDetail.job_id == job_id)
    rows = (await db.execute(q)).all()
    states = {(r[1] or "", r[0]) for r in rows}  # set of (layer, state)

    def _has(layer: str, state: str) -> bool:
        return (layer, state) in states

    if _has("supervisor", "failed"):
        return {"state": "failed", "cause": "supervisor"}
    if _has("coordinator", "failed"):
        return {"state": "failed", "cause": "finalize"}
    if _has("agent", "failed"):
        return {"state": "failed", "cause": "agent"}
    if _has("coordinator", "completed") and _has("agent", "completed"):
        return {"state": "completed", "cause": None}
    return {"state": "indeterminate", "cause": None}


domain = EventDomain(
    model_name="job",
    detail_model=JobDetail,
    router=router,
)
