"""Domain detail table infrastructure.

Each domain maps the second segment of an event type (<layer>.<domain>.<state>)
to a SQLAlchemy detail table and a FastAPI router.

Domain registry is built lazily via discover_domains().
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter

from pasloe.models import Base


class EventDetailBase(Base):
    """Base class for all detail_* tables."""

    __abstract__ = True

    @classmethod
    def from_event(cls, event_id: str, event_type: str, data: dict[str, Any]) -> "EventDetailBase":
        raise NotImplementedError

    def to_payload(self) -> dict[str, Any]:
        raise NotImplementedError


@dataclass
class EventDomain:
    model_name: str          # second segment of event type, e.g. "job"
    detail_model: type[EventDetailBase]
    router: APIRouter


def domain_from_event_type(event_type: str) -> str | None:
    """Extract the domain (second segment) from '<layer>.<domain>.<state>'."""
    parts = event_type.split(".", 2)
    return parts[1] if len(parts) >= 2 else None


def discover_domains() -> dict[str, EventDomain]:
    """Return mapping of domain_name → EventDomain."""
    from pasloe.domains.jobs import domain as jobs_domain
    from pasloe.domains.tasks import domain as tasks_domain
    from pasloe.domains.llm import domain as llm_domain
    from pasloe.domains.tools import domain as tools_domain
    from pasloe.domains.observations import domain as observations_domain
    from pasloe.domains.stages import domain as stages_domain
    from pasloe.domains.capabilities import domain as capabilities_domain

    domains = [
        jobs_domain,
        tasks_domain,
        llm_domain,
        tools_domain,
        observations_domain,
        stages_domain,
        capabilities_domain,
    ]
    return {d.model_name: d for d in domains}
