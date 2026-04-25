"""SQLAlchemy ORM models for Pasloe v2.

Schema mirrors v1's domain-table model:
  sources          — registered event producers
  events           — append-only main table (no job_id column; domain-specific
                     fields live in detail_* tables)
  ingress_events   — two-stage ingest buffer (idempotency + retry)
  outbox_events    — delivery outbox for future webhook/projector pipelines

Domain detail tables (in pasloe.domains.*):
  detail_jobs / detail_tasks / detail_llm / detail_tools
"""

from __future__ import annotations

import datetime

from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Index, Integer,
    String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------------------
# sources
# ---------------------------------------------------------------------------

class SourceRecord(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    metadata_: Mapped[object] = mapped_column(
        "metadata", JSONB, nullable=False, server_default="{}"
    )
    push_key_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    allowed_event_types: Mapped[object] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    allowed_type_prefixes: Mapped[object] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    registered_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# ---------------------------------------------------------------------------
# events  (main append-only table)
# ---------------------------------------------------------------------------

class EventRecord(Base):
    """Immutable, globally ordered event.

    No job_id column — domain-specific fields (job_id, task_id, …) live in
    detail_* tables, keeping this table generic and compact.
    """

    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String, primary_key=True)   # ULID
    source_id: Mapped[str] = mapped_column(
        String, ForeignKey("sources.id"), nullable=False
    )
    type: Mapped[str] = mapped_column(String, nullable=False)
    ts: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    data: Mapped[object] = mapped_column(JSONB, nullable=False, server_default="{}")

    __table_args__ = (
        Index("idx_events_ts", "ts"),
        Index("idx_events_source_id", "source_id"),
        Index("idx_events_type", "type"),
    )


# ---------------------------------------------------------------------------
# ingress_events  (two-stage ingest buffer)
# ---------------------------------------------------------------------------

class IngressRecord(Base):
    """Accepted-but-not-yet-committed event; promotes to events + detail_*."""

    __tablename__ = "ingress_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str] = mapped_column(String, nullable=False)
    type: Mapped[str] = mapped_column(String, nullable=False)
    data: Mapped[object] = mapped_column(JSONB, nullable=False, server_default="{}")
    idempotency_key: Mapped[str | None] = mapped_column(String, nullable=True)
    accepted_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    committed_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    status: Mapped[str] = mapped_column(
        String, nullable=False, server_default="accepted"
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    next_attempt_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    lease_owner: Mapped[str | None] = mapped_column(String, nullable=True)
    lease_until: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str] = mapped_column(Text, nullable=False, server_default="")

    __table_args__ = (
        UniqueConstraint(
            "source_id", "idempotency_key",
            name="uq_ingress_source_idempotency",
        ),
        Index("idx_ingress_status_next_attempt", "status", "next_attempt_at"),
        Index("idx_ingress_lease_until", "lease_until"),
        Index("idx_ingress_accepted_at", "accepted_at"),
    )


# ---------------------------------------------------------------------------
# outbox_events  (delivery outbox for future webhook/projector pipelines)
# ---------------------------------------------------------------------------

class OutboxRecord(Base):
    """Pending delivery to a named pipeline (e.g. 'webhook', 'projector')."""

    __tablename__ = "outbox_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    event_id: Mapped[str] = mapped_column(String, nullable=False)
    source_id: Mapped[str] = mapped_column(String, nullable=False)
    type: Mapped[str] = mapped_column(String, nullable=False)
    data: Mapped[object] = mapped_column(JSONB, nullable=False, server_default="{}")
    event_ts: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    pipeline: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(
        String, nullable=False, server_default="pending"
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    next_attempt_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    lease_owner: Mapped[str | None] = mapped_column(String, nullable=True)
    lease_until: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    processed_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("event_id", "pipeline", name="uq_outbox_event_pipeline"),
        Index(
            "idx_outbox_pipeline_status_next",
            "pipeline", "status", "next_attempt_at",
        ),
        Index("idx_outbox_lease_until", "lease_until"),
    )
