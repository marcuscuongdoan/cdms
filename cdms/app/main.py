"""CDMS entrypoint: FastAPI app, DB migrations + pool, scheduler and background workers."""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import uploads, webhooks
from app.config import get_settings
from app.db.invariants import check_invariants
from app.db.migrate import wait_and_migrate
from app.db.pool import make_pool
from app.ingestion.excel import UploadWorker
from app.ingestion.polling import Poller
from app.vietful_client import VietfulClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("cdms")


async def register_webhook_forever(client: VietfulClient, url: str) -> None:
    """Vietful may be down when CDMS starts: keep trying until registration succeeds."""
    delay = 1.0
    while True:
        try:
            await client.register_webhook(url)
            log.info("registered webhook %s at Vietful", url)
            return
        except Exception as e:  # noqa: BLE001
            log.warning("webhook registration failed (%s), retrying in %.0fs", type(e).__name__, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    applied = await asyncio.to_thread(wait_and_migrate, s.database.dsn)
    log.info("migrations applied: %s", applied or "none (up to date)")
    pool = make_pool(s.database)
    await pool.open(wait=True, timeout=30)
    client = VietfulClient(s.vietful, s.retry)
    poller = Poller(pool, client, s.vietful.page_size)
    worker = UploadWorker(pool, s.excel_upload.chunk_size)
    app.state.pool, app.state.vietful, app.state.poller, app.state.upload_worker = pool, client, poller, worker

    now = datetime.now(timezone.utc)
    scheduler = AsyncIOScheduler(timezone="UTC")
    if s.polling.enabled:
        scheduler.add_job(poller.run_safe, "interval", seconds=s.polling.interval_seconds, id="poll",
                          max_instances=1, coalesce=True, next_run_time=now)
    if s.excel_upload.enabled:
        scheduler.add_job(worker.resume_pending, "interval", seconds=s.excel_upload.resume_interval_seconds,
                          id="excel-resume", max_instances=1, coalesce=True, next_run_time=now)
    scheduler.start()

    bg: list[asyncio.Task] = []
    if s.webhook.enabled and s.webhook.register_with_vietful and s.webhook.callback_url:
        bg.append(asyncio.create_task(register_webhook_forever(client, s.webhook.callback_url)))
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)
        for t in bg:
            t.cancel()
        await worker.stop()
        await client.aclose()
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


@app.post("/admin/poll")
async def poll_now(request: Request) -> dict:
    """Trigger a poll run immediately (demo / tests)."""
    return await request.app.state.poller.run_safe()


@app.get("/admin/status")
async def status(request: Request) -> dict:
    async with request.app.state.pool.connection() as conn:
        cp = await (await conn.execute(
            "SELECT run_id, status, last_page, stats, started_at, updated_at, completed_at "
            "FROM sync_checkpoints WHERE source = 'vietful_products'")).fetchone()
        by_source = dict(await (await conn.execute(
            "SELECT source, count(*) FROM product_changes GROUP BY source")).fetchall())
        by_type = dict(await (await conn.execute(
            "SELECT change_type, count(*) FROM product_changes GROUP BY change_type")).fetchall())
        products = (await (await conn.execute("SELECT count(*) FROM products_current")).fetchone())[0]
        jobs = dict(await (await conn.execute(
            "SELECT status, count(*) FROM upload_jobs GROUP BY status")).fetchall())
    keys = ["run_id", "status", "last_page", "stats", "started_at", "updated_at", "completed_at"]
    return {"products": products, "changes_by_source": by_source, "changes_by_type": by_type,
            "polling": {"checkpoint": dict(zip(keys, cp)) if cp else None,
                        "last_result": request.app.state.poller.last_result},
            "upload_jobs": jobs}
