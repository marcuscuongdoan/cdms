"""Emulating clients without CDMS: event model, retry semantics, Excel compatibility."""
import asyncio
import json

import httpx

from app.ingestion.excel import RowError, read_rows, row_to_product
from callback_client import CallbackClient, EventSource, parse_phases
from gen_excel import build_rows, write_xlsx
from fake_products import ProductFaker


def test_parse_phases():
    assert parse_phases("10:20,500:5") == [(10.0, 20.0), (500.0, 5.0)]


def test_event_source_creates_then_updates_within_universe():
    src = EventSource(id_start=100, id_count=5, update_ratio=0.5, seed=1)
    events = [src.next_event() for _ in range(50)]
    ids = {e["data"]["productId"] for e in events}
    assert ids <= set(range(100, 105))
    first = {}
    for e in events:
        first.setdefault(e["data"]["productId"], e["eventType"])
    assert set(first.values()) == {"product.created"}  # first event of each product is a create
    assert len({e["eventId"] for e in events}) == 50


def test_retry_keeps_same_payload_and_event_ids():
    bodies, statuses = [], [503, 500, 200]

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(req.content)
        st = statuses.pop(0)
        if st != 200:
            return httpx.Response(st)
        evts = json.loads(req.content)
        evts = evts if isinstance(evts, list) else [evts]
        return httpx.Response(200, json={"results": [{"eventId": e["eventId"], "outcome": "NEW"} for e in evts]})

    async def t():
        c = CallbackClient("http://cdms", max_retries=5, transport=httpx.MockTransport(handler))
        src = EventSource(1, 10, 0.0, 3)
        ok = await c.send([src.next_event(), src.next_event()])
        await c.aclose()
        return ok, c

    ok, c = asyncio.run(t())
    assert ok and c.stats["retries"] == 2 and c.outcomes["NEW"] == 2
    assert len(set(bodies)) == 1  # identical payload on every attempt


def test_non_retryable_rejection_is_not_retried():
    calls = []

    async def t():
        c = CallbackClient("http://cdms", transport=httpx.MockTransport(
            lambda r: calls.append(1) or httpx.Response(422)))
        ok = await c.send([EventSource(1, 1, 0, 1).next_event()])
        await c.aclose()
        return ok, c
    ok, c = asyncio.run(t())
    assert not ok and len(calls) == 1 and c.stats["rejected_422"] == 1


def test_generated_excel_is_parsed_by_cdms(tmp_path):
    import random
    faker = ProductFaker(5)
    products = [faker.product(2_000_000 + i) for i in range(200)]
    rows, expected = build_rows(products, faker, 0.2, 0.1, 0.05, random.Random(5))
    path = tmp_path / "g.xlsx"
    write_xlsx(str(path), rows)
    fields, parsed = read_rows(path)
    ok = bad = 0
    for _, r in parsed:
        try:
            row_to_product(fields, r)
            ok += 1
        except RowError:
            bad += 1
    assert bad == expected["invalid"]
    assert ok == len(rows) - expected["invalid"]
