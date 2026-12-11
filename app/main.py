"""The FastAPI application: start-up tasks, the nightly job, CORS, the API routes and the request log."""

import os
import logging
import time
from contextlib import asynccontextmanager

from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request

from api.api_v1.api import api_router

from core.config import settings
from init.init_gatekeeper import register_apis_to_gatekeeper
from init.init_soil_values import insert_soil_values_into_db

from jobs.background_tasks import get_weather_data
from logging_config import configure_logging

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """At start-up: logging, the built-in soil types, the nightly ETo job and (with GateKeeper) registration."""
    configure_logging()
    insert_soil_values_into_db()
    # At 22:07 rather than on the hour, when Open-Meteo is busiest and has refused requests.
    scheduler.add_job(get_weather_data, 'cron', day_of_week='*', hour=22, minute=7, second=0)
    scheduler.start()
    if settings.USING_GATEKEEPER:
        register_apis_to_gatekeeper()
    yield
    scheduler.shutdown()

app = FastAPI(
    title="Irrigation Management", openapi_url="/api/v1/openapi.json", lifespan=lifespan
)


jobstores = {
    'default': MemoryJobStore()
}

scheduler = AsyncIOScheduler(jobstores=jobstores)


if settings.CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.include_router(api_router, prefix="/api/v1")


@app.get("/version", include_in_schema=False)
def version():
    """The commit this image was built from (OPENAGRI_COMMIT, set at build time), for the GateKeeper's version
    check. Not in the API documentation and not registered with the GateKeeper (it is asked at the internal
    address)."""
    return {"service": "irrigation", "commit": os.environ.get("OPENAGRI_COMMIT", "").strip()}

logger = logging.getLogger(__name__)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """One log line per request: method, path (without the query string), status and duration."""
    start_time = time.time()
    response = await call_next(request)
    duration = time.time() - start_time
    logger.info(f"{request.method} {request.url.path} - {response.status_code} - {duration:.4f}s")
    return response
