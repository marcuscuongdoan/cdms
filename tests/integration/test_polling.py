import asyncio

import pytest

from app.db.invariants import check_invariants
from app.ingestion.polling import poll_once
from app.vietful_client import RetryableStatus
from tests.integration.fake_vietful import FakeVietful, make_product


async def q(pool, sql, params=()):
    async with pool.connection() as conn:
        return await (await conn.execute(sql, params)).fetchall()


async def consistent(pool):
    async with pool.connection() as conn:
        assert await check_invariants(conn) == {}


def test_full_scan_then_only_changes(run):
    fake = FakeVietful(25)  # 3 pages of 10

    async def t(pool):
        client = fake.client()
        r1 = await poll_once(pool, client, 10)
        assert r1["NEW"] == 25 and r1["pages"] == 3
        r2 = await poll_once(pool, client, 10)
        assert r2["UNCHANGED"] == 25 and "NEW" not in r2 and "UPDATE" not in r2
        assert (await q(pool, "SELECT count(*) FROM product_changes"))[0][0] == 25

        fake.products[3]["color"] = "blue"
        fake.products[17]["isActive"] = False
        fake.products[26] = make_product(26)
        r3 = await poll_once(pool, client, 10)
        assert (r3.get("UPDATE"), r3.get("NEW")) == (2, 1)
        assert (await q(pool, "SELECT count(*) FROM product_changes"))[0][0] == 28
        (status, last_page), = await q(pool, "SELECT status, last_page FROM sync_checkpoints")
        assert status == "completed" and last_page == 2
        await consistent(pool)
        await client.aclose()
    run(t)


def test_exact_multiple_of_page_size_ends_on_empty_page(run):
    fake = FakeVietful(20)

    async def t(pool):
        client = fake.client()
        r = await poll_once(pool, client, 10)
        assert r["NEW"] == 20 and r["pages"] == 3 and fake.pages_requested == [0, 1, 2]
        await client.aclose()
    run(t)


def test_crash_mid_scan_resumes_from_checkpoint(run):
    fake = FakeVietful(35)
    fake.fail_pages[2] = -1  # Vietful keeps failing on page 2

    async def t(pool):
        client = fake.client(max_attempts=2)
        with pytest.raises(RetryableStatus):
            await poll_once(pool, client, 10)
        (status, last_page, stats), = await q(pool, "SELECT status, last_page, stats FROM sync_checkpoints")
        assert status == "running" and last_page == 1 and "page 2" in stats["last_error"]
        assert (await q(pool, "SELECT count(*) FROM product_changes"))[0][0] == 20  # pages 0,1 committed

        fake.fail_pages.clear()
        fake.pages_requested.clear()
        r = await poll_once(pool, client, 10)
        assert fake.pages_requested[0] == 2            # resumed, did not restart at 0
        assert r["NEW"] == 35                          # run totals include pre-crash pages
        assert (await q(pool, "SELECT count(*) FROM product_changes"))[0][0] == 35
        await consistent(pool)
        await client.aclose()
    run(t)


def test_transient_errors_are_retried(run):
    fake = FakeVietful(15)
    fake.fail_pages[0] = 2  # two 500s then OK

    async def t(pool):
        client = fake.client(max_attempts=4)
        r = await poll_once(pool, client, 10)
        assert r["NEW"] == 15 and fake.pages_requested.count(0) == 3
        await client.aclose()
    run(t)


def test_revoked_token_is_renewed(run):
    fake = FakeVietful(15)

    async def t(pool):
        client = fake.client()
        await poll_once(pool, client, 10)
        fake.tokens.clear()  # Vietful revokes every token
        fake.products[1]["color"] = "blue"
        r = await poll_once(pool, client, 10)
        assert r["UPDATE"] == 1 and fake.token_requests >= 2
        await client.aclose()
    run(t)


def test_concurrent_poll_runs_are_serialized(run):
    fake = FakeVietful(30)

    async def t(pool):
        client = fake.client()
        r1, r2 = await asyncio.gather(poll_once(pool, client, 10), poll_once(pool, client, 10))
        skipped = [r for r in (r1, r2) if "skipped" in r]
        assert len(skipped) <= 1
        assert (await q(pool, "SELECT count(*) FROM product_changes"))[0][0] == 30
        await consistent(pool)
        await client.aclose()
    run(t)


def test_invalid_items_are_skipped_not_fatal(run):
    fake = FakeVietful(5)
    fake.products[99] = {"productId": None, "sku": "broken"}

    async def t(pool):
        client = fake.client()
        r = await poll_once(pool, client, 10)
        assert r["NEW"] == 5 and r["invalid"] == 1
        await client.aclose()
    run(t)
