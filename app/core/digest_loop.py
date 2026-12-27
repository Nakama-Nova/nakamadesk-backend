"""Runs the 9:00 PM IST daily owner WhatsApp digest check inside the API process."""

import asyncio
import logging

from starlette.concurrency import run_in_threadpool

from app.db.session import SessionLocal
from app.services import owner_digest_service

logger = logging.getLogger(__name__)

EVERY_SECONDS = 600


def _tick() -> None:
    db = SessionLocal()
    try:
        owner_digest_service.run_digest_if_due(db)
    finally:
        db.close()


async def run() -> None:
    while True:
        await asyncio.sleep(EVERY_SECONDS)
        try:
            await run_in_threadpool(_tick)
        except Exception:
            logger.exception("The daily owner digest run failed")
