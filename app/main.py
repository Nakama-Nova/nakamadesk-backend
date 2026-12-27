"""
NakamaDesk FastAPI Application Entry Point.

Initializes the FastAPI app, registers middleware, and includes all API routers.
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.api import (
    access,
    account,
    activity,
    app_updates,
    assets,
    assistant,
    attendance,
    auth,
    backup,
    bom,
    budgets,
    challans,
    comments,
    customers,
    dashboard,
    demo_agreements,
    demo_partners,
    demolition,
    designs,
    estimates,
    events,
    expenses,
    health,
    iam,
    invoices,
    items,
    journal,
    lab,
    labour,
    leave,
    letters,
    loans,
    machines,
    masters,
    media,
    notifications,
    office,
    online_payments,
    orders,
    payroll,
    people,
    plant_units,
    pos,
    production,
    public,
    purchases,
    raw_materials,
    reports,
    restorations,
    returns,
    safety,
    sales,
    scans,
    shifts,
    shop_settings,
    site,
    sms_settings,
    statutory,
    stock_locations,
    sync,
    tasks,
    team,
    timber,
    tools,
    uploads,
    wages,
    whatsapp_bot,
)
from app.core import alerts_loop, db_errors, digest_loop, finance_loop, push_loop
from app.core.activity import ActivityMiddleware
from app.core.cache import PublicCacheMiddleware
from app.core.config import settings
from app.core.middleware import (
    HideSecretInAccessLog,
    SecurityHeadersMiddleware,
    TimingMiddleware,
)
from app.finance import api as finance_api


@asynccontextmanager
async def lifespan(_app):
    """While the server runs, send the owner's alert mail and keep the ledger posted
    (neither under tests)."""
    tasks = []
    if os.getenv("ENV") != "test":
        if settings.ALERTS_ENABLED:
            tasks.append(asyncio.create_task(alerts_loop.run()))
        if settings.FINANCE_AUTO_POST:
            tasks.append(asyncio.create_task(finance_loop.run()))
        if settings.FCM_SERVICE_ACCOUNT:
            tasks.append(asyncio.create_task(push_loop.run()))
        tasks.append(asyncio.create_task(digest_loop.run()))
    yield
    for task in tasks:
        task.cancel()


# The API docs and schema list every route: keep them for development only.
app = FastAPI(
    lifespan=lifespan,
    title="NakamaDesk API",
    version="0.1.0",
    docs_url=None if settings.IS_PROD else "/docs",
    redoc_url=None,
    openapi_url=None if settings.IS_PROD else "/openapi.json",
)

logging.getLogger("uvicorn.access").addFilter(HideSecretInAccessLog())
db_errors.install(app)

app.add_middleware(PublicCacheMiddleware)  # first = innermost: hits get all headers
app.add_middleware(ActivityMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(TimingMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1000)  # the 3D viewer scripts are large

# The website (another origin) calls the API from the browser: allow only the
# origins listed in CORS_ORIGINS. Empty = none (default).
if settings.CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "Authorization"],  # a signed-in shopper
    )

app.include_router(access.router)
app.include_router(activity.router)
app.include_router(backup.router)
app.include_router(labour.router)
app.include_router(demolition.router)
app.include_router(demo_partners.router)
app.include_router(loans.router)
app.include_router(demo_agreements.router)
app.include_router(office.notice)
app.include_router(office.details)
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(items.router)
app.include_router(sales.router)
app.include_router(reports.router)
app.include_router(customers.router)
app.include_router(invoices.router)
app.include_router(returns.router)
app.include_router(dashboard.router)
app.include_router(raw_materials.router)
app.include_router(bom.router)
app.include_router(attendance.router)
app.include_router(plant_units.router)
app.include_router(statutory.router)
app.include_router(timber.router)
app.include_router(pos.router)
app.include_router(team.router)
app.include_router(tasks.router)
app.include_router(leave.router)
app.include_router(shifts.shifts)
app.include_router(shifts.holidays)
app.include_router(people.router)
app.include_router(people.options_router)
app.include_router(stock_locations.router)
app.include_router(account.router)
app.include_router(machines.router)
app.include_router(budgets.router)
app.include_router(finance_api.router)
app.include_router(iam.router)
app.include_router(tools.router)
app.include_router(wages.router)
app.include_router(expenses.router)
app.include_router(payroll.router)
app.include_router(sync.router)
app.include_router(orders.router)
app.include_router(estimates.router)
app.include_router(production.router)
app.include_router(purchases.router)
app.include_router(assets.router)
app.include_router(public.router)
app.include_router(online_payments.router)
app.include_router(whatsapp_bot.router)
app.include_router(sms_settings.router)
app.include_router(shop_settings.router)
app.include_router(media.router)
app.include_router(uploads.router)
app.include_router(lab.router)
app.include_router(scans.router)
app.include_router(restorations.router)
app.include_router(designs.router)
app.include_router(letters.router)
app.include_router(challans.router)
app.include_router(safety.router)
app.include_router(comments.router)
app.include_router(site.router)
app.include_router(journal.router)
app.include_router(notifications.router)
app.include_router(events.router)
app.include_router(assistant.router)
app.include_router(app_updates.router)
app.include_router(masters.suppliers)
app.include_router(masters.categories)
app.include_router(masters.inventory)
app.mount("/lab/static", StaticFiles(directory=lab.STATIC_DIR), name="lab-static")


@app.get("/")
def root():
    """
    Root endpoint for health check and API status.

    Returns:
        dict: A simple status message.
    """
    return {"message": "NakamaDesk Backend Running"}


@app.get("/ready", include_in_schema=False)
def ready():
    """Readiness probe verifying PostgreSQL connectivity."""
    from fastapi.responses import JSONResponse
    from sqlalchemy import text

    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ready", "db": "ok"}
    except Exception:
        return JSONResponse(
            status_code=503, content={"status": "degraded", "db": "error"}
        )
    finally:
        db.close()


@app.get("/robots.txt", include_in_schema=False)
def robots_txt():
    """Keep search engines off the API while allowing public media."""
    return PlainTextResponse("User-agent: *\nAllow: /media/\nDisallow: /\n")
