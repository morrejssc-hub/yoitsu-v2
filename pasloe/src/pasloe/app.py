"""Pasloe v2 FastAPI application."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from pasloe.database import close_engine, init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield
    await close_engine()


def create_app() -> FastAPI:
    app = FastAPI(title="Pasloe v2", version="0.1.0", lifespan=lifespan)

    from pasloe.api import router
    app.include_router(router)

    return app


app = create_app()
