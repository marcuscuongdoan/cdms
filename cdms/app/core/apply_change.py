"""The single idempotent write path shared by polling, webhook and Excel.

Contract: the caller opens the transaction and decides when to commit, e.g.

    async with pool.connection() as conn:
        async with conn.transaction():
            res = await apply_change(conn, product, "webhook", event_id=evt["eventId"],
                                     observed_at=evt["occurredAt"])
            # (polling) update sync_checkpoints here, in the same transaction

Steps (all inside that transaction):
  1. event_id given -> INSERT INTO ingest_inbox ... ON CONFLICT DO NOTHING.
     Conflict => the event was already processed (committed) -> DUPLICATE_EVENT.
     A concurrent duplicate blocks on the unique index until the first tx ends.
  2. INSERT INTO products_current ... ON CONFLICT DO NOTHING -> inserted => NEW (version 1).
  3. Otherwise SELECT ... FOR UPDATE (per-product row lock, serializes all writers):
       observed_at older than current.observed_at -> STALE (out-of-order, skip)
       same hash                                  -> UNCHANGED (bump observed_at only)
       different hash                             -> UPDATE (version+1, field diff)
If the transaction rolls back (crash, DB down, bug) nothing is stored — not even the
inbox row — so the redelivered event/row/page is processed normally later.
That is "effectively exactly-once": at-least-once delivery + idempotent apply.
"""
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.core.hashing import diff, hash_normalized, normalize

SOURCES = frozenset({"polling", "webhook", "excel"})


class Outcome(str, Enum):
    NEW = "NEW"
    UPDATE = "UPDATE"
    UNCHANGED = "UNCHANGED"
    STALE = "STALE"
    DUPLICATE_EVENT = "DUPLICATE_EVENT"


@dataclass(frozen=True)
class ApplyResult:
    outcome: Outcome
    product_id: int
    version: int | None = None
    change_id: int | None = None

    @property
    def stored(self) -> bool:
        return self.outcome in (Outcome.NEW, Outcome.UPDATE)


async def apply_change(conn: AsyncConnection, product: dict, source: str,
                       event_id: str | None = None, observed_at: datetime | None = None) -> ApplyResult:
    if source not in SOURCES:
        raise ValueError(f"unknown source {source!r}")
    if product.get("productId") in (None, ""):
        raise ValueError("product has no productId")
    norm = normalize(product)
    pid = norm["productId"]
    h = hash_normalized(norm)

    # 1. idempotency on the event
    if event_id is not None:
        cur = await conn.execute(
            "INSERT INTO ingest_inbox (source, event_id, product_id) VALUES (%s, %s, %s) "
            "ON CONFLICT DO NOTHING RETURNING 1", (source, event_id, pid))
        if await cur.fetchone() is None:
            return ApplyResult(Outcome.DUPLICATE_EVENT, pid)

    # 2. brand-new product?
    cur = await conn.execute(
        "INSERT INTO products_current (product_id, content_hash, data, version, observed_at) "
        "VALUES (%s, %s, %s, 1, %s) ON CONFLICT (product_id) DO NOTHING RETURNING product_id",
        (pid, h, Jsonb(norm), observed_at))
    if await cur.fetchone() is not None:
        change_id = await _insert_change(conn, pid, 1, "NEW", h, None, norm, None,
                                         source, event_id, observed_at)
        result = ApplyResult(Outcome.NEW, pid, 1, change_id)
    else:
        # 3. existing product: lock its row, compare
        cur = await conn.execute(
            "SELECT content_hash, data, version, observed_at FROM products_current "
            "WHERE product_id = %s FOR UPDATE", (pid,))
        cur_hash, cur_data, version, cur_observed = await cur.fetchone()
        if observed_at is not None and cur_observed is not None and observed_at < cur_observed:
            result = ApplyResult(Outcome.STALE, pid, version)
        elif cur_hash == h:
            if observed_at is not None and (cur_observed is None or observed_at > cur_observed):
                await conn.execute("UPDATE products_current SET observed_at = %s WHERE product_id = %s",
                                   (observed_at, pid))
            result = ApplyResult(Outcome.UNCHANGED, pid, version)
        else:
            new_version = version + 1
            await conn.execute(
                "UPDATE products_current SET content_hash = %s, data = %s, version = %s, "
                "observed_at = GREATEST(observed_at, %s::timestamptz), updated_at = now() "
                "WHERE product_id = %s",
                (h, Jsonb(norm), new_version, observed_at, pid))
            change_id = await _insert_change(conn, pid, new_version, "UPDATE", h, cur_hash, norm,
                                             diff(cur_data, norm), source, event_id, observed_at)
            result = ApplyResult(Outcome.UPDATE, pid, new_version, change_id)

    if event_id is not None:
        await conn.execute("UPDATE ingest_inbox SET outcome = %s WHERE source = %s AND event_id = %s",
                           (result.outcome.value, source, event_id))
    return result


@dataclass(frozen=True)
class ChangeInput:
    product: dict
    event_id: str | None = None
    observed_at: datetime | None = None


async def apply_batch(conn: AsyncConnection, items: list[ChangeInput], source: str) -> list[ApplyResult]:
    """Apply many inputs in the caller's transaction; results are returned in INPUT order.

    Items are processed sorted by productId so concurrent batches always take row locks in
    the same order (no deadlocks between polling / webhook / Excel batches). The sort is
    stable, so several inputs for the same product keep their original relative order
    (e.g. a later Excel row wins over an earlier one).
    """
    order = sorted(range(len(items)), key=lambda i: int(items[i].product["productId"]))
    results: list[ApplyResult | None] = [None] * len(items)
    for i in order:
        it = items[i]
        results[i] = await apply_change(conn, it.product, source, event_id=it.event_id,
                                        observed_at=it.observed_at)
    return results  # type: ignore[return-value]


async def _insert_change(conn, pid, version, change_type, h, prev_hash, norm, d, source,
                         event_id, observed_at) -> int:
    cur = await conn.execute(
        "INSERT INTO product_changes (product_id, version, change_type, content_hash, prev_hash, "
        "data, diff, source, source_event_id, observed_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING change_id",
        (pid, version, change_type, h, prev_hash, Jsonb(norm), Jsonb(d) if d is not None else None,
         source, event_id, observed_at))
    return (await cur.fetchone())[0]
