"""Excel upload endpoints (step 4)."""
from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/uploads", tags=["excel"])


@router.post("")
async def upload_excel() -> dict:
    # TODO(step 4): save file, sha256 -> upload_jobs (unique), process rows in chunks in background
    raise HTTPException(status_code=501, detail="not implemented yet")


@router.get("/{job_id}")
async def upload_status(job_id: str) -> dict:
    # TODO(step 4)
    raise HTTPException(status_code=501, detail="not implemented yet")
