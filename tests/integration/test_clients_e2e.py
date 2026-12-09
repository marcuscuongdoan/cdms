"""Emulating clients against the real CDMS app: what they send is what CDMS stores."""
import asyncio
import random

import httpx

import callback_client
from fake_products import ProductFaker
from gen_excel import build_rows
from tests.excel_helpers import xlsx_bytes
from tests.integration.test_api import wait_job


def test_generated_excel_matches_expected_outcomes(api):
    faker = ProductFaker(9)
    products = [faker.product(2_000_000 + i) for i in range(120)]
    rows, expected = build_rows(products, faker, 0.15, 0.1, 0.05, random.Random(9))
    r = api.post("/uploads", files={"file": ("gen.xlsx", xlsx_bytes(rows))})
    job = wait_job(api, r.json()["job_id"], timeout=60)
    exp = expected["outcomes_on_empty_cdms"]
    got = {k: job["stats"].get(k, 0) for k in exp}
    assert got == exp
    assert api.get("/admin/invariants").json()["ok"] is True


def test_callback_client_spike_with_duplicates(api):
    def forward(req: httpx.Request) -> httpx.Response:  # httpx -> FastAPI TestClient
        r = api.post("/webhooks/products", content=req.content, headers={"content-type": "application/json"})
        return httpx.Response(r.status_code, content=r.content, headers={"content-type": "application/json"})

    args = callback_client.build_parser().parse_args(
        ["--url", "http://cdms", "--phases", "50:0.5,300:0.5,50:0.5", "--batch-size", "5",
         "--concurrency", "10", "--dup-rate", "0.3", "--id-count", "40", "--seed", "3"])
    res = asyncio.run(callback_client.run(args, transport=httpx.MockTransport(forward)))

    out = res["outcomes"]
    assert res["stats"].get("gave_up", 0) == 0
    assert set(k for k in out if k.startswith("dup:")) <= {"dup:DUPLICATE_EVENT"}  # redeliveries never stored
    stored = out.get("NEW", 0) + out.get("UPDATE", 0)
    st = api.get("/admin/status").json()
    assert sum(st["changes_by_source"].values()) == stored
    assert st["products"] == out.get("NEW", 0)
    assert api.get("/admin/invariants").json()["ok"] is True
