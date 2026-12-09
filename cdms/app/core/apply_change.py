"""The single idempotent write path shared by polling, webhook and Excel (step 3).

In ONE transaction:
  1. INSERT INTO ingest_inbox(source, event_id) ON CONFLICT DO NOTHING -> conflict => already processed
  2. SELECT ... FROM products_current WHERE product_id = %s FOR UPDATE
  3. no row             -> insert change NEW + products_current
     hash differs and updatedAt >= current -> insert change UPDATE (+ diff) + update current
     otherwise          -> skip (duplicate or out-of-order)
  4. (polling) advance sync_checkpoints in the same transaction
"""
from enum import Enum


class Outcome(str, Enum):
    NEW = "NEW"
    UPDATE = "UPDATE"
    DUPLICATE = "DUPLICATE"
    STALE = "STALE"


async def apply_change(conn, product: dict, source: str, event_id: str) -> Outcome:
    raise NotImplementedError
