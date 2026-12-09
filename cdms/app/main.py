"""CDMS entrypoint: FastAPI app + scheduler lifecycle."""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import uploads, webhooks
from app.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    # TODO(step 3): open psycopg connection pool, run migrations
    # TODO(step 4): start APScheduler polling job if settings.polling.enabled
    yield
    # TODO: shutdown scheduler, close pool


app = FastAPI(title="Change Data Management Service", lifespan=lifespan)
app.include_router(webhooks.router)
app.include_router(uploads.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
