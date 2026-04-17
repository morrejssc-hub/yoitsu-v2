"""SQLAlchemy ORM models for Pasloe v2.

Two tables:
  events  — low-frequency lifecycle events, permanently retained
  traces  — high-frequency execution detail, may be TTL'd
"""

from __future__ import annotations

from sqlalchemy import DateTime, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class EventRecord(Base):
    """Lifecycle event — immutable, append-only."""

    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    type: Mapped[str] = mapped_column(String, nullable=False)
    source_id: Mapped[str] = mapped_column(String, nullable=False)
    job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    ts: Mapped[object] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    data: Mapped[object] = mapped_column(JSONB, nullable=False, default=dict)

    __table_args__ = (
        Index("idx_events_type", "type"),
        Index("idx_events_job_id", "job_id"),
        Index("idx_events_source_id", "source_id"),
        Index("idx_events_ts", "ts"),
    )


class TraceRecord(Base):
    """Execution trace — high-frequency, indexed by type prefix."""

    __tablename__ = "traces"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    type: Mapped[str] = mapped_column(String, nullable=False)
    source_id: Mapped[str] = mapped_column(String, nullable=False)
    job_id: Mapped[str] = mapped_column(String, nullable=False)
    ts: Mapped[object] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    data: Mapped[object] = mapped_column(JSONB, nullable=False, default=dict)

    __table_args__ = (
        # text_pattern_ops enables LIKE 'llm.%' prefix filtering
        Index("idx_traces_type_prefix", "type", postgresql_ops={"type": "text_pattern_ops"}),
        Index("idx_traces_job_id", "job_id"),
        Index("idx_traces_job_type", "job_id", "type"),
        Index("idx_traces_ts", "ts"),
    )
