"""Excel (.xlsx) ingestion: parsing + resumable, idempotent job processing.

File format: first sheet, header row 1 with ALL ProductDto columns (case-insensitive):
productId, sku, partnerSKU, productName, assetType, hasSerial, hasExpiration, color, size,
description, isActive, units, categories. Extra columns are ignored.
  * booleans: TRUE/FALSE, 1/0, yes/no
  * units: "PCS;BOX" (or a JSON array)
  * categories: "HOME:Home;ELEC:Electronics" (or a JSON array of {categoryCode, categoryName})
All columns are required so that a row is a full snapshot (a missing column would look
like a change to null).

Each data row is an event with id "<file_sha256>:<excel_row_number>". Rows are applied in
chunks; each chunk + upload_jobs.last_row commit in ONE transaction, so an interrupted job
resumes after the last committed row and nothing is applied twice.
"""
import asyncio
import json
import logging
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

import openpyxl
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.core.apply_change import ChangeInput, apply_batch
from app.core.hashing import TRACKED_FIELDS
from app.db.tx import advisory_lock, run_in_tx

log = logging.getLogger("cdms.excel")
FIELD_BY_LOWER = {f.lower(): f for f in TRACKED_FIELDS}
BOOL_FIELDS = {"hasSerial", "hasExpiration", "isActive"}
MAX_ERRORS_KEPT = 50


class ExcelFormatError(Exception):
    """The whole file is unusable (job fails)."""


class RowError(Exception):
    """One row is invalid (row skipped, recorded in job stats)."""


# ------------------------------------------------------------------ parsing (pure)
def _parse_int(v: Any, field: str) -> int:
    if isinstance(v, bool) or v is None or (isinstance(v, str) and not v.strip()):
        raise RowError(f"{field} is required")
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str) and v.strip().lstrip("-").isdigit():
        return int(v.strip())
    raise RowError(f"{field} must be an integer, got {v!r}")


def _parse_bool(v: Any, field: str) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in ("true", "yes", "1", "false", "no", "0"):
        return v.strip().lower() in ("true", "yes", "1")
    raise RowError(f"{field} must be a boolean, got {v!r}")


def _parse_str(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v)


def _parse_units(v: Any) -> list[str]:
    if v is None or (isinstance(v, str) and not v.strip()):
        return []
    s = str(v).strip()
    if s.startswith("["):
        try:
            data = json.loads(s)
        except json.JSONDecodeError as e:
            raise RowError(f"units: invalid JSON ({e.msg})")
        if not isinstance(data, list):
            raise RowError("units: JSON must be an array")
        return [str(x) for x in data]
    return [u.strip() for u in s.replace(",", ";").split(";") if u.strip()]


def _parse_categories(v: Any) -> list[dict]:
    if v is None or (isinstance(v, str) and not v.strip()):
        return []
    s = str(v).strip()
    if s.startswith("["):
        try:
            data = json.loads(s)
        except json.JSONDecodeError as e:
            raise RowError(f"categories: invalid JSON ({e.msg})")
        if not isinstance(data, list) or not all(isinstance(c, dict) for c in data):
            raise RowError("categories: JSON must be an array of objects")
        return [{"categoryCode": c.get("categoryCode"), "categoryName": c.get("categoryName")} for c in data]
    out = []
    for part in s.split(";"):
        if not part.strip():
            continue
        code, _, name = part.partition(":")
        out.append({"categoryCode": code.strip() or None, "categoryName": name.strip() or None})
    return out


def map_header(header: list[Any]) -> list[str | None]:
    """Map raw header cells to canonical field names (None = ignored column)."""
    mapped = [FIELD_BY_LOWER.get(str(h).strip().lower()) if h is not None else None for h in header]
    missing = [f for f in TRACKED_FIELDS if f not in mapped]
    if missing:
        raise ExcelFormatError(f"missing required columns: {', '.join(missing)}")
    return mapped


def row_to_product(fields: list[str | None], row: tuple) -> dict:
    p: dict[str, Any] = {}
    for f, v in zip(fields, row):
        if f is None:
            continue
        if f == "productId":
            p[f] = _parse_int(v, f)
        elif f in BOOL_FIELDS:
            p[f] = _parse_bool(v, f)
        elif f == "units":
            p[f] = _parse_units(v)
        elif f == "categories":
            p[f] = _parse_categories(v)
        else:
            p[f] = _parse_str(v)
    if "productId" not in p:  # row shorter than header
        raise RowError("productId is required")
    for f in BOOL_FIELDS:
        if f not in p:
            raise RowError(f"{f} is required")
    return p


def read_rows(path: str | Path) -> tuple[list[str | None], list[tuple[int, tuple]]]:
    """Return (mapped header, [(excel_row_number, values)]) skipping fully empty rows."""
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:  # zipfile.BadZipFile, InvalidFileException, ...
        raise ExcelFormatError(f"cannot open workbook: {type(e).__name__}") from e
    try:
        it = wb.active.iter_rows(values_only=True)
        header = next(it, None)
        if header is None:
            raise ExcelFormatError("empty sheet")
        fields = map_header(list(header))
        rows = []
        for n, r in enumerate(it, start=2):
            if r is None or all(v is None or (isinstance(v, str) and not v.strip()) for v in r):
                continue
            rows.append((n, r))
        return fields, rows
    finally:
        wb.close()


# ------------------------------------------------------------------ job processing
def _job_lock_key(job_id: uuid.UUID) -> int:
    return (job_id.int >> 66) + 1_000_000  # positive, fits bigint, away from other lock keys


async def _set_status(pool, job_id, status: str, error: str | None = None) -> None:
    async with pool.connection() as conn:
        await conn.execute("UPDATE upload_jobs SET status = %s, error = COALESCE(%s, error), updated_at = now() "
                           "WHERE job_id = %s", (status, error, job_id))


async def process_job(pool: AsyncConnectionPool, job_id: uuid.UUID, chunk_size: int) -> dict:
    async with advisory_lock(pool, _job_lock_key(job_id)) as got:
        if not got:
            return {"skipped": "job is being processed elsewhere"}
        async with pool.connection() as conn:
            job = await (await conn.execute(
                "SELECT file_sha256, stored_path, status, last_row, stats FROM upload_jobs WHERE job_id = %s",
                (job_id,))).fetchone()
        if job is None:
            return {"skipped": "unknown job"}
        sha, path, status, last_row, stats = job
        if status in ("completed", "failed"):
            return {"skipped": f"job already {status}"}
        await _set_status(pool, job_id, "processing")
        try:
            fields, rows = await asyncio.to_thread(read_rows, path)
        except (ExcelFormatError, FileNotFoundError) as e:
            await _set_status(pool, job_id, "failed", str(e))
            log.warning("upload job %s failed: %s", job_id, e)
            return {"failed": str(e)}

        stats = dict(stats or {})
        errors: list = list(stats.get("errors", []))
        totals = Counter({k: v for k, v in stats.items() if isinstance(v, int)})
        pending = [(n, r) for n, r in rows if n > last_row]
        if last_row:
            log.info("resuming upload job %s after row %d (%d rows left)", job_id, last_row, len(pending))

        for start in range(0, len(pending), chunk_size):
            chunk = pending[start:start + chunk_size]
            inputs, chunk_errors = [], []
            for n, r in chunk:
                try:
                    inputs.append(ChangeInput(row_to_product(fields, r), f"{sha}:{n}", None))
                except RowError as e:
                    chunk_errors.append({"row": n, "error": str(e)})

            async def tx(conn, inputs=inputs, chunk_errors=chunk_errors, chunk_last=chunk[-1][0]):
                results = await apply_batch(conn, inputs, "excel")
                c = Counter(r.outcome.value for r in results)
                c["invalid_rows"] += len(chunk_errors)
                new_stats = {**dict(totals + c), "errors": (errors + chunk_errors)[:MAX_ERRORS_KEPT]}
                await conn.execute(
                    "UPDATE upload_jobs SET last_row = %s, total_rows = %s, stats = %s, updated_at = now() "
                    "WHERE job_id = %s", (chunk_last, len(rows), Jsonb(new_stats), job_id))
                return c

            totals += await run_in_tx(pool, tx)
            errors = (errors + chunk_errors)[:MAX_ERRORS_KEPT]

        async with pool.connection() as conn:
            await conn.execute("UPDATE upload_jobs SET status = 'completed', total_rows = %s, updated_at = now() "
                               "WHERE job_id = %s", (len(rows), job_id))
        result = {"job_id": str(job_id), "rows": len(rows), **dict(totals)}
        log.info("upload job completed: %s", result)
        return result


class UploadWorker:
    """Runs upload jobs in background tasks; resume_pending() picks up interrupted jobs."""

    def __init__(self, pool: AsyncConnectionPool, chunk_size: int):
        self.pool, self.chunk_size = pool, chunk_size
        self._running: dict[uuid.UUID, asyncio.Task] = {}

    def kick(self, job_id: uuid.UUID) -> None:
        if job_id in self._running:
            return
        task = asyncio.create_task(self._run(job_id))
        self._running[job_id] = task

    async def _run(self, job_id: uuid.UUID) -> None:
        try:
            await process_job(self.pool, job_id, self.chunk_size)
        except Exception as e:  # noqa: BLE001 — stays 'processing', resumed later
            log.warning("upload job %s interrupted, will resume: %s: %s", job_id, type(e).__name__, e)
        finally:
            self._running.pop(job_id, None)

    async def resume_pending(self) -> int:
        try:
            async with self.pool.connection() as conn:
                ids = [r[0] for r in await (await conn.execute(
                    "SELECT job_id FROM upload_jobs WHERE status IN ('pending', 'processing') "
                    "ORDER BY created_at")).fetchall()]
        except Exception as e:  # noqa: BLE001
            log.warning("cannot list pending upload jobs: %s", type(e).__name__)
            return 0
        for job_id in ids:
            self.kick(job_id)
        return len(ids)

    async def stop(self) -> None:
        for t in list(self._running.values()):
            t.cancel()
