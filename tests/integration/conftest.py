"""Integration tests against a real PostgreSQL.

CDMS_TEST_DSN        database used by tests (wiped before every test), e.g. .../cdms_test
CDMS_TEST_ADMIN_DSN  any existing database, used to CREATE the test database if missing
Run via `make test-docker` (compose service "tests"), which sets both.
"""
import asyncio
import os

import psycopg
import pytest
import yaml

from app.db.migrate import run_migrations

DSN = os.getenv("CDMS_TEST_DSN")
ADMIN_DSN = os.getenv("CDMS_TEST_ADMIN_DSN")

pytestmark = pytest.mark.skipif(not DSN, reason="CDMS_TEST_DSN not set (run `make test-docker`)")


def _ensure_database() -> None:
    dbname = psycopg.conninfo.conninfo_to_dict(DSN)["dbname"]
    with psycopg.connect(ADMIN_DSN or DSN, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{dbname}"')


@pytest.fixture()
def dsn():
    if not DSN:
        pytest.skip("CDMS_TEST_DSN not set")
    _ensure_database()
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    run_migrations(DSN)
    return DSN


@pytest.fixture()
def run(dsn):
    """run(async_fn) -> executes async_fn(pool) in a fresh event loop with an open pool."""
    from psycopg_pool import AsyncConnectionPool

    def _run(fn, max_size: int = 20):
        async def main():
            pool = AsyncConnectionPool(dsn, min_size=1, max_size=max_size, open=False)
            await pool.open(wait=True)
            try:
                return await fn(pool)
            finally:
                await pool.close()
        return asyncio.run(main())
    return _run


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
