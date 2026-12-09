"""Scheduled polling of Vietful GET /api/v1/Products.

The API has no "updated since" filter and no total count, so each run is a FULL SCAN:
PageIndex 0, 1, 2 ... until a page returns fewer than PageSize items. Products are listed
in productId order and Vietful has no deletes, so pages are stable while scanning (new
products only append at the end).

Per page, ONE transaction does: apply_batch(page) + sync_checkpoints.last_page = page.
=> a crash (CDMS, DB, host) or a Vietful outage mid-scan leaves the checkpoint at the last
committed page; the next run RESUMES from the following page of the same run_id.
Re-reading a page is harmless (unchanged products are not stored again).
"""
import logging
import uuid
from collections import Counter
from datetime import datetime, timezone

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.core.apply_change import ChangeInput, apply_batch
from app.db.tx import advisory_lock, run_in_tx
from app.vietful_client import VietfulClient

log = logging.getLogger("cdms.polling")
SOURCE = "vietful_products"
POLL_LOCK_KEY = 72_635_402


async def _start_or_resume(pool: AsyncConnectionPool) -> tuple[uuid.UUID, int, dict]:
    async def tx(conn):
        row = await (await conn.execute(
            "SELECT run_id, status, last_page, stats FROM sync_checkpoints WHERE source = %s FOR UPDATE",
            (SOURCE,))).fetchone()
        if row and row[1] == "running":
            log.info("resuming poll run %s from page %d", row[0], row[2] + 1)
            return row[0], row[2] + 1, dict(row[3] or {})
        run_id = uuid.uuid4()
        await conn.execute(
            "INSERT INTO sync_checkpoints (source, run_id, status, last_page, stats) "
            "VALUES (%s, %s, 'running', -1, '{}') "
            "ON CONFLICT (source) DO UPDATE SET run_id = EXCLUDED.run_id, status = 'running', last_page = -1, "
            "stats = '{}', started_at = now(), updated_at = now(), completed_at = NULL",
            (SOURCE, run_id))
        return run_id, 0, {}
    return await run_in_tx(pool, tx)


async def poll_once(pool: AsyncConnectionPool, client: VietfulClient, page_size: int) -> dict:
    """One (possibly resumed) full scan. Raises if Vietful/DB fail; progress is kept."""
    async with advisory_lock(pool, POLL_LOCK_KEY) as got:
        if not got:
            return {"skipped": "another poll is running"}
        run_id, page, stats = await _start_or_resume(pool)
        totals = Counter({k: v for k, v in stats.items() if isinstance(v, int)})
        while True:
            observed_at = datetime.now(timezone.utc)  # taken BEFORE the read (stale guard)
            try:
                items = await client.list_products(page, page_size)
            except Exception as e:
                await _record_error(pool, run_id, f"page {page}: {type(e).__name__}: {e}")
                raise
            valid = [p for p in items if p.get("productId") not in (None, "")]
            done = len(items) < page_size

            async def tx(conn, page=page, valid=valid, done=done):
                results = await apply_batch(conn, [ChangeInput(p, None, observed_at) for p in valid], "polling")
                c = Counter(r.outcome.value for r in results)
                c["pages"] += 1
                c["invalid"] += len(items) - len(valid)
                new_totals = totals + c
                await conn.execute(
                    "UPDATE sync_checkpoints SET last_page = %s, stats = %s, updated_at = now(), "
                    "status = CASE WHEN %s THEN 'completed' ELSE status END, "
                    "completed_at = CASE WHEN %s THEN now() ELSE completed_at END "
                    "WHERE source = %s AND run_id = %s",
                    (page, Jsonb(dict(new_totals)), done, done, SOURCE, run_id))
                return c

            totals += await run_in_tx(pool, tx)
            if done:
                break
            page += 1
        result = {"run_id": str(run_id), **dict(totals)}
        log.info("poll run completed: %s", result)
        return result


async def _record_error(pool: AsyncConnectionPool, run_id, msg: str) -> None:
    try:
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE sync_checkpoints SET stats = stats || jsonb_build_object('last_error', %s::text), "
                "updated_at = now() WHERE source = %s AND run_id = %s", (msg, SOURCE, run_id))
    except Exception:  # DB may be the thing that is down
        log.exception("could not record poll error")


class Poller:
    """Scheduler-facing wrapper: never raises, remembers the last result."""

    def __init__(self, pool: AsyncConnectionPool, client: VietfulClient, page_size: int):
        self.pool, self.client, self.page_size = pool, client, page_size
        self.last_result: dict | None = None

    async def run_safe(self) -> dict:
        try:
            self.last_result = await poll_once(self.pool, self.client, self.page_size)
        except Exception as e:  # noqa: BLE001 — will resume on next tick
            log.warning("poll run interrupted, will resume next tick: %s: %s", type(e).__name__, e)
            self.last_result = {"error": f"{type(e).__name__}: {e}"}
        return self.last_result
