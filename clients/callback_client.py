"""EmulatingCallbackClient: pushes product events to the CDMS webhook.

    python callback_client.py --rate 50 --duration 30
    python callback_client.py --phases 10:20,500:10,10:20 --batch-size 20 --dup-rate 0.1

* Keeps an in-memory model of N products (ids from --id-start) and emits
  product.created / product.updated events at the requested rate (phases = spikes).
* At-least-once: a request that fails (network error, timeout, 5xx, 429) is retried
  with backoff using the SAME payload / eventIds.
* --dup-rate re-sends an already acknowledged request on purpose: CDMS must answer
  DUPLICATE_EVENT and store nothing.
* Prints a JSON summary (outcome counts, retries, latency percentiles) at the end.
"""
import argparse
import asyncio
import json
import os
import random
import statistics
import time
import uuid
from collections import Counter
from datetime import datetime, timezone

import httpx

from fake_products import ProductFaker

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def parse_phases(spec: str) -> list[tuple[float, float]]:
    """"10:20,500:10" -> [(10 ev/s, 20 s), (500 ev/s, 10 s)]"""
    out = []
    for part in spec.split(","):
        rate, _, secs = part.partition(":")
        out.append((float(rate), float(secs)))
    return out


class EventSource:
    def __init__(self, id_start: int, id_count: int, update_ratio: float, seed: int):
        self.faker = ProductFaker(seed)
        self.rng = random.Random(seed)
        self.id_start, self.id_count, self.update_ratio = id_start, id_count, update_ratio
        self.products: dict[int, dict] = {}

    def next_event(self) -> dict:
        existing = len(self.products)
        if existing and (existing >= self.id_count or self.rng.random() < self.update_ratio):
            pid = self.rng.choice(list(self.products))
            self.products[pid] = self.faker.mutate(self.products[pid])
            etype = "product.updated"
        else:
            pid = self.id_start + existing
            self.products[pid] = self.faker.product(pid)
            etype = "product.created"
        return {"eventId": str(uuid.uuid4()), "eventType": etype,
                "occurredAt": datetime.now(timezone.utc).isoformat(), "data": dict(self.products[pid])}


class CallbackClient:
    def __init__(self, url: str, max_retries: int = 10, timeout: float = 10.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.url = url.rstrip("/") + "/webhooks/products"
        self.max_retries = max_retries
        self.http = httpx.AsyncClient(timeout=timeout, transport=transport)
        self.stats = Counter()
        self.outcomes = Counter()
        self.latencies: list[float] = []
        self.phase_stats: dict[int, Counter] = {}
        self.phase_lat: dict[int, list[float]] = {}

    async def aclose(self) -> None:
        await self.http.aclose()

    async def send(self, events: list[dict], duplicate: bool = False, phase: int = 0) -> bool:
        payload = events[0] if len(events) == 1 else events
        ps = self.phase_stats.setdefault(phase, Counter())
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                r = await self.http.post(self.url, json=payload)
            except httpx.TransportError as e:
                self.stats[f"error_{type(e).__name__}"] += 1
                ps["errors"] += 1
                r = None
            if r is not None and r.status_code == 200:
                lat = time.perf_counter() - t0
                self.latencies.append(lat)
                self.phase_lat.setdefault(phase, []).append(lat)
                ps["requests_ok"] += 1
                if not duplicate:
                    ps["events_acked"] += len(events)
                self.stats["requests_ok"] += 1
                self.stats["events_dup_sent" if duplicate else "events_sent"] += len(events)
                for res in r.json()["results"]:
                    self.outcomes[("dup:" if duplicate else "") + res["outcome"]] += 1
                return True
            if r is not None and r.status_code not in RETRYABLE_STATUS:
                self.stats[f"rejected_{r.status_code}"] += 1
                return False
            if r is not None:
                self.stats[f"status_{r.status_code}"] += 1
                ps[f"status_{r.status_code}"] += 1
            if attempt < self.max_retries:
                self.stats["retries"] += 1
                ps["retries"] += 1
                await asyncio.sleep(min(5.0, 0.2 * 2 ** attempt) * random.uniform(0.5, 1.5))
        self.stats["gave_up"] += 1
        return False

    @staticmethod
    def _pcts(values: list[float]) -> dict:
        lat = sorted(values)
        if not lat:
            return {"p50": None, "p95": None, "p99": None, "max": None, "mean": None}
        pct = lambda q: round(lat[min(len(lat) - 1, int(q * len(lat)))] * 1000, 1)  # noqa: E731
        return {"p50": pct(0.5), "p95": pct(0.95), "p99": pct(0.99), "max": round(lat[-1] * 1000, 1),
                "mean": round(statistics.mean(lat) * 1000, 1)}

    def summary(self) -> dict:
        return {"stats": dict(self.stats), "outcomes": dict(self.outcomes), "latency_ms": self._pcts(self.latencies)}


async def run(args, transport: httpx.AsyncBaseTransport | None = None) -> dict:
    phases = parse_phases(args.phases) if args.phases else [(args.rate, args.duration)]
    source = EventSource(args.id_start, args.id_count, args.update_ratio, args.seed)
    client = CallbackClient(args.url, args.max_retries, transport=transport)
    rng = random.Random(args.seed + 1)
    sem = asyncio.Semaphore(args.concurrency)
    tasks: set[asyncio.Task] = set()

    async def fire(batch: list[dict], phase: int) -> None:
        async with sem:
            ok = await client.send(batch, phase=phase)
            if ok and rng.random() < args.dup_rate:
                await client.send(batch, duplicate=True, phase=phase)

    def launch(batch: list[dict], phase: int) -> None:
        t = asyncio.create_task(fire(batch, phase))
        tasks.add(t)
        t.add_done_callback(tasks.discard)

    t_start = time.perf_counter()
    phase_info = []
    for idx, (rate, secs) in enumerate(phases):
        tick, owed, generated = 0.1, 0.0, 0
        p_start = time.perf_counter()
        phase_end = p_start + secs
        pending: list[dict] = []
        while time.perf_counter() < phase_end:
            owed += rate * tick
            while owed >= 1:
                pending.append(source.next_event())
                generated += 1
                owed -= 1
                if len(pending) >= args.batch_size:
                    launch(pending, idx)
                    pending = []
            await asyncio.sleep(tick)
        if pending:
            launch(pending, idx)
        phase_info.append({"target_eps": rate, "seconds": secs, "generated": generated,
                           "wall_s": round(time.perf_counter() - p_start, 2), "in_flight_at_end": len(tasks)})
    if tasks:
        await asyncio.gather(*tasks)
    await client.aclose()
    result = client.summary()
    result["phases"] = [
        {**info, **dict(client.phase_stats.get(i, {})),
         "acked_eps": round(client.phase_stats.get(i, Counter())["events_acked"] / info["seconds"], 1),
         "latency_ms": client._pcts(client.phase_lat.get(i, []))}
        for i, info in enumerate(phase_info)]
    result["elapsed_s"] = round(time.perf_counter() - t_start, 2)
    result["products_modelled"] = len(source.products)
    if getattr(args, "final_state_file", ""):
        with open(args.final_state_file, "w", encoding="utf-8") as f:
            json.dump(list(source.products.values()), f)
    return result


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.getenv("CDMS_URL", "http://localhost:8000"))
    ap.add_argument("--rate", type=float, default=float(os.getenv("CB_RATE", 20)), help="events per second")
    ap.add_argument("--duration", type=float, default=float(os.getenv("CB_DURATION", 30)), help="seconds")
    ap.add_argument("--phases", default=os.getenv("CB_PHASES", ""), help="rate:seconds,... (overrides --rate/--duration)")
    ap.add_argument("--batch-size", type=int, default=int(os.getenv("CB_BATCH_SIZE", 1)))
    ap.add_argument("--concurrency", type=int, default=int(os.getenv("CB_CONCURRENCY", 20)))
    ap.add_argument("--dup-rate", type=float, default=float(os.getenv("CB_DUP_RATE", 0.05)))
    ap.add_argument("--update-ratio", type=float, default=0.6, help="share of events that update an existing product")
    ap.add_argument("--id-start", type=int, default=1_000_000)
    ap.add_argument("--id-count", type=int, default=5_000, help="size of the product universe")
    ap.add_argument("--max-retries", type=int, default=10)
    ap.add_argument("--seed", type=int, default=int(os.getenv("CB_SEED", 7)))
    ap.add_argument("--final-state-file", default="", help="write the final product states (JSON) here")
    return ap


def main() -> None:
    print(json.dumps(asyncio.run(run(build_parser().parse_args())), indent=2))


if __name__ == "__main__":
    main()
