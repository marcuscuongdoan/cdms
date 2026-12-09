"""Webhook push: product events -> registered subscriber endpoints.

At-least-once: each event is retried with exponential backoff until the subscriber
returns 2xx or attempts run out. The same eventId is kept on every retry. Optional
duplicate injection (VIETFUL_WEBHOOK_DUP_RATE) re-sends already-delivered events.
"""
import asyncio
import json
import logging
import os
import random

import httpx

from .settings import settings

log = logging.getLogger("vietful.webhooks")


class WebhookDispatcher:
    def __init__(self) -> None:
        self.subscribers: list[str] = []
        self.queue: asyncio.Queue[tuple[str, dict, int]] | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.stats = {"delivered": 0, "failed_attempts": 0, "dropped": 0, "duplicates_sent": 0}
        self._tasks: list[asyncio.Task] = []

    def _file(self) -> str:
        return settings.state_file + ".subscribers.json" if settings.state_file else ""

    def load(self) -> None:
        f = self._file()
        if f and os.path.exists(f):
            with open(f, encoding="utf-8") as fh:
                self.subscribers = list(json.load(fh))

    def add(self, endpoint: str) -> None:
        if endpoint not in self.subscribers:
            self.subscribers.append(endpoint)
            f = self._file()
            if f:
                tmp = f + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(self.subscribers, fh)
                os.replace(tmp, f)

    async def start(self, workers: int = 4) -> None:
        self.loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue()
        self.client = httpx.AsyncClient(timeout=5)
        self._tasks = [asyncio.create_task(self._worker()) for _ in range(workers)]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await self.client.aclose()

    def on_event(self, event: dict) -> None:
        """Store listener; may be called from worker threads (sync endpoints)."""
        if not self.subscribers or self.loop is None or self.queue is None:
            return
        for url in list(self.subscribers):
            self.loop.call_soon_threadsafe(self.queue.put_nowait, (url, event, 1))

    async def _worker(self) -> None:
        assert self.queue is not None
        while True:
            url, event, attempt = await self.queue.get()
            try:
                r = await self.client.post(url, json=event)
                ok = 200 <= r.status_code < 300
            except httpx.HTTPError:
                ok = False
            if ok:
                self.stats["delivered"] += 1
                if random.random() < settings.webhook_dup_rate:
                    self.stats["duplicates_sent"] += 1
                    self.queue.put_nowait((url, event, settings.webhook_max_attempts))  # one extra send
                continue
            self.stats["failed_attempts"] += 1
            if attempt >= settings.webhook_max_attempts:
                self.stats["dropped"] += 1
                log.warning("dropping event %s for %s after %d attempts", event["eventId"], url, attempt)
                continue
            asyncio.create_task(self._requeue(url, event, attempt + 1))

    async def _requeue(self, url: str, event: dict, attempt: int) -> None:
        await asyncio.sleep(min(30.0, 0.5 * 2 ** (attempt - 1)) * random.uniform(0.8, 1.2))
        assert self.queue is not None
        self.queue.put_nowait((url, event, attempt))


dispatcher = WebhookDispatcher()
