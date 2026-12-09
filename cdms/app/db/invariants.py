"""Correctness checks over the Change Database ("no old data, no duplicated data").

Each query returns violating rows; an empty result for every check == consistent.
Used by integration/failure/load tests and exposed at GET /admin/invariants.
"""
from psycopg import AsyncConnection

CHECKS: dict[str, str] = {
    # two consecutive versions of a product with the same content => duplicate change stored
    "consecutive_duplicate": """
        SELECT product_id, version FROM (
            SELECT product_id, version, content_hash,
                   lag(content_hash) OVER (PARTITION BY product_id ORDER BY version) AS prev
            FROM product_changes) t
        WHERE prev = content_hash""",
    # prev_hash must equal the hash of the previous version (no lost/forked history)
    "broken_chain": """
        SELECT product_id, version FROM (
            SELECT product_id, version, prev_hash,
                   lag(content_hash) OVER (PARTITION BY product_id ORDER BY version) AS prev
            FROM product_changes) t
        WHERE prev_hash IS DISTINCT FROM prev""",
    # versions must be exactly 1..n
    "version_gap": """
        SELECT product_id FROM product_changes
        GROUP BY product_id HAVING count(*) <> max(version) OR min(version) <> 1""",
    # current state must equal the latest change
    "current_mismatch": """
        SELECT c.product_id FROM products_current c
        LEFT JOIN LATERAL (SELECT version, content_hash FROM product_changes pc
                           WHERE pc.product_id = c.product_id
                           ORDER BY version DESC LIMIT 1) l ON true
        WHERE l.version IS DISTINCT FROM c.version OR l.content_hash IS DISTINCT FROM c.content_hash""",
    # an event id may produce at most one change
    "event_multiple_changes": """
        SELECT source, source_event_id FROM product_changes
        WHERE source_event_id IS NOT NULL
        GROUP BY source, source_event_id HAVING count(*) > 1""",
}


async def check_invariants(conn: AsyncConnection) -> dict[str, list[tuple]]:
    """Return {check_name: violating_rows} for checks that failed (empty dict == OK)."""
    failed: dict[str, list[tuple]] = {}
    for name, sql in CHECKS.items():
        rows = await (await conn.execute(sql)).fetchall()
        if rows:
            failed[name] = rows
    return failed
