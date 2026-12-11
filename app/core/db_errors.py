"""
Two people saving the same thing at once is not a server fault.

Postgres (or SQLAlchemy's version check on items) stops one of the two transactions
and nothing of it is saved. Answer 409 "try again" instead of a 500.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm.exc import StaleDataError

logger = logging.getLogger(__name__)

# deadlock detected, serialization failure, waited longer than lock_timeout
BUSY = {"40P01", "40001", "55P03"}
MESSAGE = "Someone else was saving this at the same moment. Please try again."


def _busy(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Write conflict on %s %s: %s", request.method, request.url.path, exc)
    return JSONResponse({"detail": MESSAGE}, status_code=409)


def _operational(request: Request, exc: OperationalError) -> JSONResponse:
    if getattr(exc.orig, "pgcode", None) not in BUSY:
        raise exc  # the database is really in trouble: stays a 500
    return _busy(request, exc)


def install(app: FastAPI) -> None:
    app.add_exception_handler(StaleDataError, _busy)
    app.add_exception_handler(OperationalError, _operational)
