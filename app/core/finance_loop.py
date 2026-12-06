"""Writes new and changed records into the ledger every few minutes inside the API process,
so nobody has to remember to post them. Running it again changes nothing."""

import asyncio
import logging

from starlette.concurrency import run_in_threadpool

from app.db.session import SessionLocal
from app.finance import projector

logger = logging.getLogger(__name__)

FIRST_AFTER_SECONDS = 30
EVERY_SECONDS = 300


def run_once() -> None:
    db = SessionLocal()
    try:
        r = projector.project(db)
    finally:
        db.close()
    if r.posted or r.reversed:
        logger.info("Ledger: posted %s, reversed %s", r.posted, r.reversed)
    for p in r.problems:
        if p.code == "cannot_post":
            logger.warning(
                "Ledger could not post %s %s: %s", p.source_type, p.source_id, p.detail
            )


async def run() -> None:
    delay = FIRST_AFTER_SECONDS
    while True:
        await asyncio.sleep(delay)
        delay = EVERY_SECONDS
        try:
            await run_in_threadpool(run_once)
        except Exception:  # the loop must outlive a bad run
            logger.exception("Posting records to the ledger failed")
