"""Async connection pool (psycopg 3)."""
from psycopg_pool import AsyncConnectionPool

from app.config import DatabaseCfg


def make_pool(cfg: DatabaseCfg) -> AsyncConnectionPool:
    # open=False: opened explicitly in the app lifespan (inside the running event loop)
    return AsyncConnectionPool(cfg.dsn, min_size=cfg.pool_min, max_size=cfg.pool_max,
                               open=False, kwargs={"autocommit": False})
