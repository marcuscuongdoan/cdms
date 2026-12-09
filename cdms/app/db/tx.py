"""Transaction helpers."""
import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Awaitable, Callable, TypeVar

import psycopg
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

log = logging.getLogger("cdms.tx")
T = TypeVar("T")
RETRYABLE = (psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure)


async def run_in_tx(pool: AsyncConnectionPool, fn: Callable[[AsyncConnection], Awaitable[T]],
                    attempts: int = 3) -> T:
    """Run fn(conn) in one transaction; retry the WHOLE transaction on deadlock/serialization errors."""
    for i in range(attempts):
        try:
            async with pool.connection() as conn:
                async with conn.transaction():
                    return await fn(conn)
        except RETRYABLE as e:
            if i == attempts - 1:
                raise
            log.warning("transaction conflict (%s), retrying", type(e).__name__)
            await asyncio.sleep(0.05 * 2 ** i)
    raise AssertionError("unreachable")


@asynccontextmanager
async def advisory_lock(pool: AsyncConnectionPool, key: int):
    """Session-level pg_try_advisory_lock held for the block. Yields True if acquired.

    Used so only one poll run / one worker per Excel job is active at a time. If the
    holding connection dies (DB restart, CDMS crash) Postgres releases the lock itself.
    """
    async with pool.connection() as conn:
        await conn.set_autocommit(True)
        got = False
        try:
            got = (await (await conn.execute("SELECT pg_try_advisory_lock(%s)", (key,))).fetchone())[0]
            yield got
        finally:
            try:
                if got:
                    await conn.execute("SELECT pg_advisory_unlock(%s)", (key,))
                await conn.set_autocommit(False)
            except psycopg.Error:
                pass  # broken connection: lock is gone with it; pool discards the connection
