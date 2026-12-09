import asyncio
import random
from datetime import datetime, timedelta, timezone

import pytest

from app.core.apply_change import ChangeInput, Outcome, apply_batch, apply_change
from app.db.invariants import check_invariants


def product(pid: int = 1, **over) -> dict:
    p = {"productId": pid, "sku": f"SKU{pid}", "partnerSKU": f"P{pid}", "productName": f"Product {pid}",
         "assetType": "Goods", "hasSerial": False, "hasExpiration": False, "color": "red", "size": "M",
         "description": "d", "isActive": True, "units": ["PCS"],
         "categories": [{"categoryCode": "HOME", "categoryName": "Home"}]}
    p.update(over)
    return p


async def apply(pool, p, source="polling", event_id=None, observed_at=None):
    async with pool.connection() as conn:
        async with conn.transaction():
            return await apply_change(conn, p, source, event_id=event_id, observed_at=observed_at)


async def rows(pool, sql, params=()):
    async with pool.connection() as conn:
        return await (await conn.execute(sql, params)).fetchall()


async def assert_consistent(pool):
    async with pool.connection() as conn:
        assert await check_invariants(conn) == {}


T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


# ------------------------------------------------------------------ basic semantics
def test_new_then_unchanged(run):
    async def t(pool):
        r1 = await apply(pool, product())
        r2 = await apply(pool, product())
        assert (r1.outcome, r1.version) == (Outcome.NEW, 1)
        assert (r2.outcome, r2.version) == (Outcome.UNCHANGED, 1)
        assert await rows(pool, "SELECT change_type, version FROM product_changes") == [("NEW", 1)]
        await assert_consistent(pool)
    run(t)


def test_update_records_version_and_diff(run):
    async def t(pool):
        await apply(pool, product())
        r = await apply(pool, product(color="blue", size="L"), source="webhook", event_id="e1")
        assert (r.outcome, r.version) == (Outcome.UPDATE, 2)
        (d, src, evt), = await rows(pool, "SELECT diff, source, source_event_id FROM product_changes WHERE version=2")
        assert d == {"color": {"old": "red", "new": "blue"}, "size": {"old": "M", "new": "L"}}
        assert (src, evt) == ("webhook", "e1")
        (data,), = await rows(pool, "SELECT data FROM products_current WHERE product_id=1")
        assert data["color"] == "blue"
        await assert_consistent(pool)
    run(t)


def test_a_b_a_revert_is_a_real_change(run):
    async def t(pool):
        outs = [(await apply(pool, product(color=c))).outcome for c in ("red", "blue", "red")]
        assert outs == [Outcome.NEW, Outcome.UPDATE, Outcome.UPDATE]
        assert len(await rows(pool, "SELECT 1 FROM product_changes")) == 3
        await assert_consistent(pool)
    run(t)


def test_noise_only_differences_are_not_changes(run):
    async def t(pool):
        await apply(pool, product())
        noisy = product(productName="  Product 1 ", avatarURL="http://x", units=["PCS"],
                        categories=[{"categoryCode": "HOME", "categoryName": "Home"}])
        assert (await apply(pool, noisy)).outcome == Outcome.UNCHANGED
    run(t)


def test_duplicate_event_id_is_ignored(run):
    async def t(pool):
        r1 = await apply(pool, product(), source="webhook", event_id="evt-1")
        # redelivery of the same event, even with different (bogus) payload, is ignored
        r2 = await apply(pool, product(color="green"), source="webhook", event_id="evt-1")
        assert r1.outcome == Outcome.NEW and r2.outcome == Outcome.DUPLICATE_EVENT
        # same id from another source is a different event
        r3 = await apply(pool, product(color="green"), source="excel", event_id="evt-1")
        assert r3.outcome == Outcome.UPDATE
        assert await rows(pool, "SELECT source, outcome FROM ingest_inbox ORDER BY source") == \
            [("excel", "UPDATE"), ("webhook", "NEW")]
    run(t)


def test_stale_out_of_order_event_is_skipped(run):
    async def t(pool):
        await apply(pool, product(color="red"), "polling", observed_at=T0)
        await apply(pool, product(color="blue"), "webhook", "e2", observed_at=T0 + timedelta(seconds=10))
        # a poll that fetched the page BEFORE the change, committed AFTER it
        r = await apply(pool, product(color="red"), "polling", observed_at=T0 + timedelta(seconds=5))
        assert r.outcome == Outcome.STALE
        (data,), = await rows(pool, "SELECT data FROM products_current")
        assert data["color"] == "blue"
        await assert_consistent(pool)
    run(t)


def test_rollback_leaves_no_trace_and_retry_succeeds(run):
    """Simulates CDMS crashing after apply_change but before COMMIT."""
    async def t(pool):
        with pytest.raises(RuntimeError):
            async with pool.connection() as conn:
                async with conn.transaction():
                    await apply_change(conn, product(), "webhook", event_id="evt-x")
                    raise RuntimeError("crash before commit")
        assert await rows(pool, "SELECT 1 FROM ingest_inbox") == []
        assert await rows(pool, "SELECT 1 FROM product_changes") == []
        r = await apply(pool, product(), "webhook", event_id="evt-x")  # redelivery
        assert r.outcome == Outcome.NEW
    run(t)


def test_invalid_input(run):
    async def t(pool):
        with pytest.raises(ValueError):
            await apply(pool, {"sku": "no id"})
        with pytest.raises(ValueError):
            await apply(pool, product(), source="ftp")
    run(t)


# ------------------------------------------------------------------ concurrency
def test_concurrent_identical_new_product_stored_once(run):
    async def t(pool):
        res = await asyncio.gather(*[apply(pool, product(7)) for _ in range(30)])
        outs = [r.outcome for r in res]
        assert outs.count(Outcome.NEW) == 1 and outs.count(Outcome.UNCHANGED) == 29
        assert len(await rows(pool, "SELECT 1 FROM product_changes")) == 1
    run(t)


def test_concurrent_redelivery_of_same_event(run):
    async def t(pool):
        res = await asyncio.gather(*[apply(pool, product(), "webhook", "same-evt") for _ in range(20)])
        outs = [r.outcome for r in res]
        assert outs.count(Outcome.NEW) == 1 and outs.count(Outcome.DUPLICATE_EVENT) == 19
        assert len(await rows(pool, "SELECT 1 FROM ingest_inbox")) == 1
    run(t)


def test_concurrent_mixed_writers_keep_invariants(run):
    """Polling + webhook + Excel hammering the same few products with flapping values."""
    async def t(pool):
        rng = random.Random(1)
        colors = ["red", "blue", "green"]
        jobs = []
        for i in range(150):
            pid = rng.randint(1, 5)
            src = rng.choice(["polling", "webhook", "excel"])
            evt = None if src == "polling" else f"{src}-{rng.randint(1, 60)}"  # some redeliveries
            jobs.append(apply(pool, product(pid, color=rng.choice(colors)), src, evt))
        res = await asyncio.gather(*jobs)
        stored = sum(r.stored for r in res)
        assert stored == len(await rows(pool, "SELECT 1 FROM product_changes"))
        await assert_consistent(pool)
    run(t)


def test_apply_batch_in_one_transaction_no_deadlock(run):
    """Overlapping batches given in opposite orders must not deadlock (sorted lock order)."""
    async def t(pool):
        async def batch(order):
            async with pool.connection() as conn:
                async with conn.transaction():
                    return await apply_batch(conn, [ChangeInput(product(pid, color="blue")) for pid in order], "polling")
        await asyncio.gather(*[batch(list(range(1, 21)) if i % 2 else list(range(20, 0, -1))) for i in range(10)])
        assert len(await rows(pool, "SELECT 1 FROM products_current")) == 20
        assert len(await rows(pool, "SELECT 1 FROM product_changes")) == 20
        await assert_consistent(pool)
    run(t)


# ------------------------------------------------------------------ invariant checker itself
def test_invariant_checker_detects_corruption(run):
    async def t(pool):
        await apply(pool, product())
        await apply(pool, product(color="blue"))
        async with pool.connection() as conn:
            await conn.execute("UPDATE products_current SET version = 5")
            failed = await check_invariants(conn)
        assert "current_mismatch" in failed
    run(t)


def test_db_rejects_duplicate_version_even_without_app_logic(run):
    async def t(pool):
        await apply(pool, product())
        import psycopg
        with pytest.raises(psycopg.errors.UniqueViolation):
            async with pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO product_changes (product_id, version, change_type, content_hash, data, source) "
                    "VALUES (1, 1, 'NEW', repeat('a', 64), '{}', 'polling')")
    run(t)


def test_apply_batch_keeps_input_order_for_same_product(run):
    async def t(pool):
        async with pool.connection() as conn:
            async with conn.transaction():
                res = await apply_batch(conn, [ChangeInput(product(2, color="red"), "f:10"),
                                               ChangeInput(product(1)),
                                               ChangeInput(product(2, color="blue"), "f:9")], "excel")
        assert [r.product_id for r in res] == [2, 1, 2]           # results in input order
        assert [r.outcome for r in res] == [Outcome.NEW, Outcome.NEW, Outcome.UPDATE]
        (data,), = await rows(pool, "SELECT data FROM products_current WHERE product_id=2")
        assert data["color"] == "blue"                             # later input wins
    run(t)
