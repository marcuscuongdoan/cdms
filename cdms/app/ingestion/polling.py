"""Scheduled polling of Vietful (step 4).

GET /api/v1/Products has no updated-since filter and no total count, so each run is a
FULL SCAN: PageIndex 0..n until a page returns fewer than PageSize items. For each page:
apply_change per product + advance sync_checkpoints(run_id, last_page) in the SAME
transaction, so a crashed run resumes from the next page.
"""


async def poll_once() -> None:
    raise NotImplementedError
