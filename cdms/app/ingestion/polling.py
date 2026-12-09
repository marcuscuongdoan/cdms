"""Scheduled polling of Vietful (step 4).

Read cursor from sync_checkpoints -> fetch pages updatedFrom cursor -> apply_change per
product -> advance checkpoint in the SAME transaction.
"""


async def poll_once() -> None:
    raise NotImplementedError
