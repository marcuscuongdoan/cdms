"""The single idempotent write path shared by polling, webhook and Excel (step 3).

In ONE transaction:
  1. INSERT INTO ingest_inbox(source, event_id) ON CONFLICT DO NOTHING -> conflict => already processed
  2. SELECT ... FROM products_current WHERE product_id = %s FOR UPDATE
  3. no row             -> insert change NEW + products_current
     hash differs       -> insert change UPDATE (+ diff) + update current
     otherwise          -> skip (DUPLICATE)
  4. (polling) advance sync_checkpoints (run_id, last_page) in the same transaction

Vietful ProductDto has no updatedAt, so there is no timestamp-based stale check:
key = productId, ordering = commit order under the per-product row lock.
"""
from enum import Enum


class Outcome(str, Enum):
    NEW = "NEW"
    UPDATE = "UPDATE"
    DUPLICATE = "DUPLICATE"


async def apply_change(conn, product: dict, source: str, event_id: str) -> Outcome:
    raise NotImplementedError
