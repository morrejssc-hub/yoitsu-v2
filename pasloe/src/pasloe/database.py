"""SQLAlchemy async engine and session factory."""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from pasloe.settings import Settings

_settings = Settings()
_engine = create_async_engine(_settings.database_url, echo=False)
_session_factory = async_sessionmaker(_engine, expire_on_commit=False)


async def init_db() -> None:
    """Create all tables on startup."""
    from pasloe.models import Base  # local import to avoid circular
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # TODO: replace startup DDL with explicit migrations before production use.
        await conn.execute(text("ALTER TABLE sources ADD COLUMN IF NOT EXISTS push_key_hash text"))
        await conn.execute(text(
            "ALTER TABLE sources ADD COLUMN IF NOT EXISTS enabled boolean NOT NULL DEFAULT true"
        ))
        await conn.execute(text(
            "ALTER TABLE sources ADD COLUMN IF NOT EXISTS allowed_event_types jsonb NOT NULL DEFAULT '[]'::jsonb"
        ))
        await conn.execute(text(
            "ALTER TABLE sources ADD COLUMN IF NOT EXISTS allowed_type_prefixes jsonb NOT NULL DEFAULT '[]'::jsonb"
        ))
        await conn.execute(text(
            "ALTER TABLE sources ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now()"
        ))


async def close_engine() -> None:
    await _engine.dispose()


async def seed_db() -> None:
    """Seed configured bootstrap records after schema creation."""
    from pasloe.bootstrap import seed_bootstrap_source

    async with _session_factory() as session:
        changed = await seed_bootstrap_source(session)
        if changed:
            await session.commit()


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with _session_factory() as session:
        yield session
