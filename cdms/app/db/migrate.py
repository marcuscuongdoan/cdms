"""Tiny SQL migration runner: applies db/migrations/*.sql in order, once each.

Uses a Postgres advisory lock so concurrent CDMS starts don't race, and waits/retries
until the database is reachable (CDMS may start before Postgres is ready, or Postgres
may be restarting).
"""
import logging
import time
from pathlib import Path

import psycopg

log = logging.getLogger("cdms.migrate")
MIGRATIONS_DIR = Path(__file__).parent / "migrations"
LOCK_KEY = 72_635_401


def wait_for_db(dsn: str, timeout: float = 60.0) -> None:
    deadline, delay = time.monotonic() + timeout, 0.5
    while True:
        try:
            with psycopg.connect(dsn, connect_timeout=5) as conn:
                conn.execute("SELECT 1")
            return
        except psycopg.OperationalError as e:
            if time.monotonic() > deadline:
                raise
            log.warning("database not ready (%s), retrying in %.1fs", e.__class__.__name__, delay)
            time.sleep(delay)
            delay = min(delay * 2, 5.0)


def run_migrations(dsn: str) -> list[str]:
    applied: list[str] = []
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
        try:
            conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                                version text PRIMARY KEY,
                                applied_at timestamptz NOT NULL DEFAULT now())""")
            done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
            for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
                if f.stem in done:
                    continue
                with conn.transaction():
                    conn.execute(f.read_text(encoding="utf-8"))
                    conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (f.stem,))
                applied.append(f.stem)
                log.info("applied migration %s", f.stem)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
    return applied


def wait_and_migrate(dsn: str) -> list[str]:
    wait_for_db(dsn)
    return run_migrations(dsn)
