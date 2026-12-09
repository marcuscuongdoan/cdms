"""CDMS entrypoint: FastAPI app, DB migrations + pool, scheduler lifecycle."""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import uploads, webhooks
from app.config import get_settings
from app.db.invariants import check_invariants
from app.db.migrate import wait_and_migrate
from app.db.pool import make_pool

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("cdms")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    applied = await asyncio.to_thread(wait_and_migrate, settings.database.dsn)
    log.info("migrations applied: %s", applied or "none (up to date)")
    pool = make_pool(settings.database)
    await pool.open(wait=True, timeout=30)
    app.state.pool = pool
    # TODO(step 4): start APScheduler polling job if settings.polling.enabled
    yield
    await pool.close()


app = FastAPI(title="Change Data Management Service", lifespan=lifespan)
app.include_router(webhooks.router)
app.include_router(uploads.router)


@app.get("/health")
def health() -> dict:
    """Liveness: the process is up."""
    return {"status": "ok"}


@app.get("/ready")
async def ready(request: Request):
    """Readiness: the database is reachable."""
    try:
        async with request.app.state.pool.connection(timeout=3) as conn:
            await conn.execute("SELECT 1")
        return {"status": "ready"}
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=503, content={"status": "unavailable", "error": type(e).__name__})


@app.get("/admin/invariants")
async def invariants(request: Request) -> dict:
    async with request.app.state.pool.connection() as conn:
        failed = await check_invariants(conn)
    return {"ok": not failed, "violations": {k: [list(r) for r in v] for k, v in failed.items()}}
