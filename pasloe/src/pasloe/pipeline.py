"""Background committer: promotes ingress_events → events + detail_*."""

from __future__ import annotations

import asyncio
import uuid

from loguru import logger

from pasloe.database import _session_factory
from pasloe.store import fail_ingress_item, lease_and_fetch_ingress, promote_ingress_item

_WORKER_ID = f"committer-{uuid.uuid4().hex[:8]}"
_POLL_INTERVAL = 1.0
_BATCH_SIZE = 50
_LEASE_SECONDS = 30


async def run_committer() -> None:
    """Infinite loop: drain ingress_events into events + detail tables."""
    logger.info(f"Ingress committer started (worker_id={_WORKER_ID})")
    while True:
        try:
            async with _session_factory() as db:
                rows = await lease_and_fetch_ingress(
                    db,
                    worker_id=_WORKER_ID,
                    batch_size=_BATCH_SIZE,
                    lease_seconds=_LEASE_SECONDS,
                )
                if rows:
                    committed = 0
                    for row in rows:
                        try:
                            await promote_ingress_item(db, row)
                            committed += 1
                        except Exception as exc:
                            logger.warning(f"Failed to promote ingress {row.id}: {exc}")
                            await fail_ingress_item(db, row, error=str(exc))
                    await db.commit()
                    logger.debug(f"Committed {committed}/{len(rows)} ingress events")
        except Exception as exc:
            logger.error(f"Committer cycle error: {exc}")
        await asyncio.sleep(_POLL_INTERVAL)
