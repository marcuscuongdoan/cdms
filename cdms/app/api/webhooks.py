"""Webhook ingestion: POST /webhooks/products

Accepts one event or an array of events:
  {"eventId": "...", "eventType": "product.created|product.updated",
   "occurredAt": "ISO-8601", "data": {ProductDto}}
All events of a request are applied in ONE transaction and the response is sent only
after COMMIT. Any failure => non-2xx, so the sender retries (at-least-once); redelivered
events are recognised by (source, eventId) and ignored => exactly-once effect.
"""
import logging
from datetime import datetime, timezone

import psycopg
from fastapi import APIRouter, HTTPException, Request
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, Field, field_validator

from app.config import get_settings
from app.core.apply_change import ChangeInput, apply_batch
from app.db.tx import run_in_tx

log = logging.getLogger("cdms.webhook")
router = APIRouter(prefix="/webhooks", tags=["webhook"])
EVENT_TYPES = {"product.created", "product.updated"}


class WebhookEvent(BaseModel):
    eventId: str = Field(min_length=1, max_length=200)
    eventType: str
    occurredAt: datetime | None = None
    data: dict

    @field_validator("data")
    @classmethod
    def _has_product_id(cls, v: dict) -> dict:
        if v.get("productId") in (None, ""):
            raise ValueError("data.productId is required")
        try:
            int(v["productId"])
        except (TypeError, ValueError):
            raise ValueError("data.productId must be an integer")
        return v

    @field_validator("occurredAt")
    @classmethod
    def _tz(cls, v: datetime | None) -> datetime | None:
        return v.replace(tzinfo=timezone.utc) if v is not None and v.tzinfo is None else v


@router.post("/products")
async def receive_products(request: Request, body: WebhookEvent | list[WebhookEvent]) -> dict:
    cfg = get_settings().webhook
    if not cfg.enabled:
        raise HTTPException(status_code=404, detail="webhook ingestion disabled")
    events = body if isinstance(body, list) else [body]
    if len(events) > cfg.max_batch_size:
        raise HTTPException(status_code=413, detail=f"max {cfg.max_batch_size} events per request")

    accepted_idx = [i for i, e in enumerate(events) if e.eventType in EVENT_TYPES]
    inputs = [ChangeInput(events[i].data, events[i].eventId, events[i].occurredAt) for i in accepted_idx]
    try:
        results = await run_in_tx(request.app.state.pool, lambda conn: apply_batch(conn, inputs, "webhook"))
    except (psycopg.OperationalError, PoolTimeout) as e:
        log.warning("webhook rejected, database unavailable: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail="database unavailable, retry later")

    outcome = {i: r.outcome.value for i, r in zip(accepted_idx, results)}  # by position, not id
    return {"received": len(events),
            "results": [{"eventId": e.eventId, "outcome": outcome.get(i, "IGNORED_EVENT_TYPE")}
                        for i, e in enumerate(events)]}
