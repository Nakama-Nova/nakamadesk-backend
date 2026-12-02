"""Runs the owner's alert mail once a minute inside the API process."""

import asyncio
import logging

from starlette.concurrency import run_in_threadpool

from app.db.session import SessionLocal
from app.services import owner_alerts

logger = logging.getLogger(__name__)

EVERY_SECONDS = 60


def _tick() -> None:
    db = SessionLocal()
    try:
        owner_alerts.run_once(db)
    finally:
        db.close()


async def run() -> None:
    while True:
        await asyncio.sleep(EVERY_SECONDS)
        try:
            await run_in_threadpool(_tick)
        except Exception:  # the loop must outlive a bad minute
            logger.exception("The owner alert run failed")
