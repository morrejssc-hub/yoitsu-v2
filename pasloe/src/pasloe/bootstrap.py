"""Pasloe startup bootstrap helpers."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from pasloe.auth import hash_push_key
from pasloe.settings import Settings
from pasloe.store import upsert_source


INTERNAL_ALLOWED_TYPE_PREFIXES = [
    "agent.",
    "coordinator.",
    "evolution.",
    "ingress.",
    "orchestrator.",
    "supervisor.",
    "trenni.",
    "trigger.",
]


async def seed_bootstrap_source(
    db: AsyncSession,
    *,
    settings: Settings | None = None,
) -> bool:
    """Seed the configured internal source with a fixed push key.

    This keeps database clears operationally cheap without reintroducing
    request-body source identity as an auth boundary.
    """
    settings = settings or Settings()
    if not settings.bootstrap_push_key:
        return False

    await upsert_source(
        db,
        source_id=settings.bootstrap_source_id,
        metadata={"kind": "yoitsu_internal", "bootstrap": True},
        push_key_hash=hash_push_key(settings.bootstrap_push_key, settings),
        allowed_type_prefixes=INTERNAL_ALLOWED_TYPE_PREFIXES,
        enabled=True,
    )
    return True
