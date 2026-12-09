"""Background task that keeps product data changing (new + modified products)."""
import asyncio
import logging

from .settings import settings
from .store import ProductStore

log = logging.getLogger("vietful.mutator")


class Mutator:
    def __init__(self, store: ProductStore) -> None:
        self.store = store
        self.paused = settings.mutate_interval <= 0
        self.interval = settings.mutate_interval if settings.mutate_interval > 0 else 5
        self.creates = settings.mutate_creates
        self.updates = settings.mutate_updates
        self.stats = {"ticks": 0, "created": 0, "updated": 0}
        self._task: asyncio.Task | None = None

    def tick(self, creates: int | None = None, updates: int | None = None) -> dict:
        c = self.creates if creates is None else creates
        u = self.updates if updates is None else updates
        for _ in range(c):
            self.store.create_fake()
        for _ in range(u):
            self.store.mutate_random()
        self.store.save()
        self.stats["ticks"] += 1
        self.stats["created"] += c
        self.stats["updated"] += u
        return {"created": c, "updated": u}

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            if not self.paused:
                try:
                    await asyncio.to_thread(self.tick)
                except Exception:  # keep the loop alive
                    log.exception("mutator tick failed")

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
