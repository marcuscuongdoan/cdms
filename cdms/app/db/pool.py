"""Async connection pool (psycopg 3)."""
from psycopg_pool import AsyncConnectionPool

from app.config import DatabaseCfg


def make_pool(cfg: DatabaseCfg) -> AsyncConnectionPool:
    # open=False: opened explicitly in the app lifespan (inside the running event loop)
    # check=: every checkout is validated, so connections broken by a Postgres restart are
    # replaced instead of failing the request; reconnect_timeout keeps retrying while the DB is down.
    return AsyncConnectionPool(cfg.dsn, min_size=cfg.pool_min, max_size=cfg.pool_max, open=False,
                               kwargs={"autocommit": False, "connect_timeout": 5},
                               check=AsyncConnectionPool.check_connection, reconnect_timeout=300)
