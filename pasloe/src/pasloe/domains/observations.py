"""detail_observations — domain detail for coordinator.analyzer.* events.

Successful analyzer results remain idempotent per
``(job_id, analyzer_name, state)``. Diagnostic events such as
``coordinator.analyzer.failed`` therefore do not block a later successful
``coordinator.analyzer.result`` event for the same analyzer.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import ForeignKey, String, UniqueConstraint, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from pasloe.database import get_session
from pasloe.models import EventRecord
from pasloe.domains import EventDetailBase, EventDomain


class ObservationDetail(EventDetailBase):
    __tablename__ = "detail_observations"

    event_id: Mapped[str] = mapped_column(
        ForeignKey("events.id"), primary_key=True
    )
    job_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    analyzer_name: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    state: Mapped[str] = mapped_column(String, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint(
            "job_id",
            "analyzer_name",
            "state",
            name="uq_observation_job_analyzer_state",
        ),
    )

    @classmethod
    def from_event(cls, event_id: str, event_type: str, data: dict[str, Any]) -> "ObservationDetail":
        state = event_type.rsplit(".", 1)[-1]
        # For coordinator.analyzer.result/failed, use data.name as analyzer_name
        analyzer_name = data.get("name") or data.get("analyzer_name") or state
        return cls(
            event_id=event_id,
            job_id=data.get("job_id") or None,
            analyzer_name=analyzer_name,
            state=state,
        )

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"state": self.state}
        if self.job_id:
            payload["job_id"] = self.job_id
        if self.analyzer_name:
            payload["analyzer_name"] = self.analyzer_name
        return payload


router = APIRouter(prefix="/observations", tags=["observations"])


@router.get("")
async def list_observations(
    job_id: str | None = None,
    analyzer_name: str | None = None,
    state: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    q = (
        select(ObservationDetail, EventRecord)
        .join(EventRecord, EventRecord.id == ObservationDetail.event_id)
        .order_by(EventRecord.ts.desc())
        .limit(limit)
    )
    if job_id:
        q = q.where(ObservationDetail.job_id == job_id)
    if analyzer_name:
        q = q.where(ObservationDetail.analyzer_name == analyzer_name)
    if state:
        q = q.where(ObservationDetail.state == state)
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
    model_name="observation",
    detail_model=ObservationDetail,
    router=router,
)
