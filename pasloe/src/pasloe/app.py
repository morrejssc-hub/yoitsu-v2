"""Pasloe v2 FastAPI application."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from pasloe.database import close_engine, init_db, seed_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await seed_db()

    from pasloe.pipeline import run_committer
    committer_task = asyncio.create_task(run_committer())

    yield

    committer_task.cancel()
    try:
        await committer_task
    except asyncio.CancelledError:
        pass
    await close_engine()


def create_app() -> FastAPI:
    app = FastAPI(title="Pasloe v2", version="0.1.0", lifespan=lifespan)

    from pasloe.api import router
    app.include_router(router)

    from pasloe.domains import discover_domains
    for domain in discover_domains().values():
        app.include_router(domain.router)

    return app


app = create_app()
