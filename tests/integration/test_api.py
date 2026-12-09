"""Webhook + Excel upload endpoints through the real FastAPI app (TestClient)."""
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import yaml

from tests.excel_helpers import row, write_xlsx, xlsx_bytes
from tests.integration.fake_vietful import make_product


@pytest.fixture()
def api(dsn, tmp_path, monkeypatch):
    cfg = {
        "database": {"dsn": dsn, "pool_min": 1, "pool_max": 10},
        "vietful": {"base_url": "http://vietful.invalid",
                    "auth": {"token_url": "http://vietful.invalid/token", "client_id": "x", "client_secret": "y"}},
        "polling": {"enabled": False},
        "webhook": {"enabled": True, "max_batch_size": 5, "register_with_vietful": False},
        "excel_upload": {"enabled": True, "storage_dir": str(tmp_path / "uploads"), "chunk_size": 3,
                         "resume_interval_seconds": 3600},
    }
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(cfg))
    monkeypatch.setenv("CDMS_CONFIG", str(p))
    from fastapi.testclient import TestClient

    from app.config import get_settings
    from app.main import app
    get_settings.cache_clear()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def evt(pid, eid=None, when=None, **over):
    return {"eventId": eid or str(uuid.uuid4()), "eventType": "product.updated",
            "occurredAt": (when or datetime.now(timezone.utc)).isoformat(), "data": make_product(pid, **over)}


def outcomes(resp):
    return [r["outcome"] for r in resp.json()["results"]]


# ------------------------------------------------------------------ webhook
def test_webhook_single_and_redelivery(api):
    e = evt(1)
    assert outcomes(api.post("/webhooks/products", json=e)) == ["NEW"]
    assert outcomes(api.post("/webhooks/products", json=e)) == ["DUPLICATE_EVENT"]
    assert api.get("/admin/invariants").json()["ok"] is True


def test_webhook_batch_with_duplicates_and_unknown_type(api):
    a, b = evt(1, "a"), evt(2, "b")
    other = {**evt(3, "c"), "eventType": "order.created"}
    r = api.post("/webhooks/products", json=[a, b, a, other, evt(1, "d", color="blue")])
    assert r.status_code == 200
    assert outcomes(r) == ["NEW", "NEW", "DUPLICATE_EVENT", "IGNORED_EVENT_TYPE", "UPDATE"]


def test_webhook_out_of_order_is_stale(api):
    t0 = datetime.now(timezone.utc)
    api.post("/webhooks/products", json=evt(1, when=t0, color="blue"))
    r = api.post("/webhooks/products", json=evt(1, when=t0 - timedelta(seconds=30), color="red"))
    assert outcomes(r) == ["STALE"]


def test_webhook_validation_and_limits(api):
    assert api.post("/webhooks/products", json={"eventId": "x", "eventType": "product.updated",
                                                "data": {"sku": "no id"}}).status_code == 422
    assert api.post("/webhooks/products", json=[evt(i) for i in range(1, 7)]).status_code == 413


# ------------------------------------------------------------------ uploads
def wait_job(api, job_id, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        j = api.get(f"/uploads/{job_id}").json()
        if j["status"] in ("completed", "failed"):
            return j
        time.sleep(0.1)
    raise AssertionError(f"job not finished: {j}")


def test_upload_processes_rows_and_dedupes_file(api):
    rows = [row(1), row(2), row(3), row(1, color="blue"), row(4, isActive="maybe"), row(5), row(2)]
    data = xlsx_bytes(rows)
    r = api.post("/uploads", files={"file": ("products.xlsx", data)})
    assert r.status_code == 202 and r.json()["duplicate"] is False
    job = wait_job(api, r.json()["job_id"])
    assert job["status"] == "completed" and job["total_rows"] == 7
    s = job["stats"]
    assert (s["NEW"], s["UPDATE"], s["UNCHANGED"], s["invalid_rows"]) == (4, 1, 1, 1)
    assert s["errors"][0]["row"] == 6  # header is row 1

    again = api.post("/uploads", files={"file": ("renamed.xlsx", data)})
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert again.json()["job_id"] == r.json()["job_id"]
    st = api.get("/admin/status").json()
    assert st["changes_by_source"] == {"excel": 5}
    assert api.get("/admin/invariants").json()["ok"] is True


def test_upload_rejects_non_xlsx_and_bad_header(api):
    assert api.post("/uploads", files={"file": ("x.csv", b"a,b\n1,2")}).status_code == 400
    r = api.post("/uploads", files={"file": ("bad.xlsx", xlsx_bytes([[1]], header=["productId"]))})
    job = wait_job(api, r.json()["job_id"])
    assert job["status"] == "failed" and "missing required columns" in job["error"]


def test_unknown_job_404(api):
    assert api.get(f"/uploads/{uuid.uuid4()}").status_code == 404
