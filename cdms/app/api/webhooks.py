"""Webhook ingestion endpoint (step 4)."""
from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/webhooks", tags=["webhook"])


@router.post("/products")
async def receive_products() -> dict:
    # TODO(step 4): validate {event_id, products[]}, apply_change in one tx, return 2xx only after commit
    raise HTTPException(status_code=501, detail="not implemented yet")
