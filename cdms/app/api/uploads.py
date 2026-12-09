"""Excel upload: POST /uploads (multipart "file"), GET /uploads/{job_id}, GET /uploads

The file is stored by content hash and a job row is created; the same content uploaded
again returns the existing job (no reprocessing). Processing runs in the background and
survives restarts (see app/ingestion/excel.py).
"""
import asyncio
import hashlib
import os
import uuid
from pathlib import Path

import psycopg
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout

from app.config import get_settings

router = APIRouter(prefix="/uploads", tags=["excel"])
JOB_COLUMNS = "job_id, filename, status, total_rows, last_row, stats, error, created_at, updated_at"


def _job_dict(row) -> dict:
    keys = [c.strip() for c in JOB_COLUMNS.split(",")]
    d = dict(zip(keys, row))
    d["job_id"] = str(d["job_id"])
    return d


def _store(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return
    tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)  # atomic


@router.post("", status_code=202)
async def upload_excel(request: Request, file: UploadFile = File(...)):
    cfg = get_settings().excel_upload
    if not cfg.enabled:
        raise HTTPException(status_code=404, detail="excel upload disabled")
    limit = cfg.max_file_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail=f"file larger than {cfg.max_file_mb} MB")
    if not data.startswith(b"PK"):
        raise HTTPException(status_code=400, detail="not an .xlsx file")
    sha = hashlib.sha256(data).hexdigest()
    path = Path(cfg.storage_dir) / f"{sha}.xlsx"
    await asyncio.to_thread(_store, path, data)

    job_id = uuid.uuid4()
    try:
        async with request.app.state.pool.connection() as conn:
            created = await (await conn.execute(
                "INSERT INTO upload_jobs (job_id, file_sha256, filename, stored_path, status) "
                "VALUES (%s, %s, %s, %s, 'pending') ON CONFLICT (file_sha256) DO NOTHING RETURNING job_id",
                (job_id, sha, file.filename, str(path)))).fetchone()
            if created is None:
                row = await (await conn.execute(
                    f"SELECT {JOB_COLUMNS} FROM upload_jobs WHERE file_sha256 = %s", (sha,))).fetchone()
                return JSONResponse(status_code=200, content=jsonable_encoder({**_job_dict(row), "duplicate": True}),
                                    headers={"Location": f"/uploads/{row[0]}"})
    except (psycopg.OperationalError, PoolTimeout):
        raise HTTPException(status_code=503, detail="database unavailable, retry later")

    request.app.state.upload_worker.kick(job_id)
    return JSONResponse(status_code=202, content={"job_id": str(job_id), "status": "pending", "duplicate": False},
                        headers={"Location": f"/uploads/{job_id}"})


@router.get("/{job_id}")
async def upload_status(request: Request, job_id: uuid.UUID) -> dict:
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute(f"SELECT {JOB_COLUMNS} FROM upload_jobs WHERE job_id = %s",
                                        (job_id,))).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="job not found")
    return _job_dict(row)


@router.get("")
async def list_uploads(request: Request, limit: int = 50) -> list[dict]:
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            f"SELECT {JOB_COLUMNS} FROM upload_jobs ORDER BY created_at DESC LIMIT %s", (min(limit, 500),))).fetchall()
    return [_job_dict(r) for r in rows]
