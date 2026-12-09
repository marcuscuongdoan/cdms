# Load tests: spikes & concurrent ingestion

Requirement: *"Test with spike and concurrent data processing mechanisms."*

The harness `load/run_load.py` (host Python 3.9+, stdlib only, reuses the failure-test
helpers) runs each scenario on a **fresh stack**, drives the ingestion mechanisms,
measures them, and then runs the **same correctness checks as the failure tests**
(invariants, CDMS == Vietful snapshot, CDMS == callback client state, Excel outcomes).

```bash
make load-tests                            # all scenarios (~12 min; resets the stack: down -v!)
make load SCENARIO=webhook-spike           # one scenario
python3 load/run_load.py --list
```
Output: `load/results/<scenario>/result.json` (raw numbers) and `load/results/report.md`.

## Scenarios

| Scenario | Load |
|---|---|
| `webhook-spike` | callback client 10 → 200 → 500 → **1000** → 10 events/s (10 s each), batches of 20, 5 % re-sends |
| `webhook-spike-small-requests` | 1 event per request: 10 → 100 → 250 → **500** → 10 requests/s, 50 concurrent |
| `all-concurrent` | **all three mechanisms at once**: webhook spike 20 → 400 → 20 ev/s + Vietful with 11k products churning (60 changes / 0.5 s, pushed as Vietful webhooks) + a poll every 5 s + a **100 000-row Excel** upload |
| `contention` | hot rows: 300 ev/s on only **50** client products (30 concurrent requests), while Vietful products are written concurrently by polling every 2 s, Vietful webhooks (250 updates/s) and an Excel export of Vietful's (already stale) snapshot |

## What is measured

| Metric | Source |
|---|---|
| Per load phase: target vs **acknowledged** events/s, requests ok, retries, 5xx, latency p50/p95/p99/max | callback client (`--phases`, per-phase stats) |
| Peak rate of committed changes, total changes | `SELECT count(*) FROM product_changes` every 2 s |
| Excel throughput (rows/s) | upload job `created_at` → `updated_at` |
| Poll full-scan duration under load vs idle | `POST /admin/poll` timings |
| CPU peak/avg and memory peak per container | `docker stats` every 2 s |

Notes on reading the numbers:
* Everything runs on one machine (Docker Desktop): the load generator, Vietful, CDMS and
  Postgres compete for the same CPUs, so absolute numbers are a lower bound for CDMS.
* CDMS runs one uvicorn worker (single process) with a 20-connection pool; every webhook
  request is one transaction committed before the response.

## Results

All four scenarios **PASS every correctness check** (invariants, CDMS == Vietful snapshot,
CDMS == callback client state with inbox rows == acknowledged events, Excel outcomes).
No request needed a retry and no 5xx occurred in any scenario.

Generated 2026-12-10 04:38:54

### webhook-spike — PASS

Webhook spike 10 → 200 → 500 → 1000 → 10 ev/s, batches of 20

| Phase | Target ev/s | Acked ev/s | Requests ok | Retries | 5xx | p50 ms | p95 ms | p99 ms | max ms |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 10 | 9.8 | 5 | 0 | 0 | 67.6 | 70.7 | 70.7 | 70.7 |
| 2 | 200 | 194 | 101 | 0 | 0 | 23.1 | 47.0 | 64.2 | 93.1 |
| 3 | 500 | 480 | 247 | 0 | 0 | 30.9 | 53.5 | 68.5 | 75.2 |
| 4 | 1000 | 950 | 492 | 0 | 0 | 52.5 | 76.1 | 96.0 | 98.0 |
| 5 | 10 | 9.7 | 6 | 0 | 0 | 46.6 | 63.1 | 63.1 | 63.1 |

| Metric | Value |
|---|---|
| Committed changes, peak rate | 939.4 /s |
| Changes stored during load | 16729 |
| cdms CPU peak / avg, mem peak | 54.8 % / 19.2 %, 52.9 MiB |
| postgres CPU peak / avg, mem peak | 61.9 % / 18.7 %, 67.0 MiB |
| vietful CPU peak / avg, mem peak | 7.8 % / 1.7 %, 57.5 MiB |

Correctness: invariants ✅, vietful_matches ✅, callback_client_matches ✅

### webhook-spike-small-requests — PASS

Request-rate spike: 1 event per request, 10 → 100 → 250 → 500 → 10 req/s

| Phase | Target ev/s | Acked ev/s | Requests ok | Retries | 5xx | p50 ms | p95 ms | p99 ms | max ms |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 10 | 9.7 | 100 | 0 | 0 | 5.6 | 23.2 | 31.5 | 31.5 |
| 2 | 100 | 98 | 1022 | 0 | 0 | 13.9 | 20.3 | 45.2 | 52.6 |
| 3 | 250 | 242.5 | 2546 | 0 | 0 | 25.6 | 46.6 | 56.2 | 67.3 |
| 4 | 500 | 490 | 5159 | 0 | 0 | 50.4 | 98.8 | 150.1 | 296.0 |
| 5 | 10 | 9.7 | 100 | 0 | 0 | 5.4 | 24.1 | 28.8 | 28.8 |

| Metric | Value |
|---|---|
| Committed changes, peak rate | 474.7 /s |
| Changes stored during load | 9209 |
| cdms CPU peak / avg, mem peak | 82.8 % / 26.6 %, 54.0 MiB |
| postgres CPU peak / avg, mem peak | 60.7 % / 19.1 %, 87.3 MiB |
| vietful CPU peak / avg, mem peak | 16.4 % / 2.2 %, 49.1 MiB |

Correctness: invariants ✅, vietful_matches ✅, callback_client_matches ✅

### all-concurrent — PASS

All three mechanisms at once: webhook spike + 10k-product Vietful churning (polls every 5 s + Vietful webhooks) + 100k-row Excel upload

| Phase | Target ev/s | Acked ev/s | Requests ok | Retries | 5xx | p50 ms | p95 ms | p99 ms | max ms |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 20 | 19.9 | 15 | 0 | 0 | 491.9 | 2853.0 | 2853.0 | 2853.0 |
| 2 | 400 | 386 | 400 | 0 | 0 | 245.9 | 3998.4 | 9011.3 | 9500.2 |
| 3 | 20 | 19.9 | 27 | 0 | 0 | 42.7 | 74.8 | 84.0 | 84.0 |

| Metric | Value |
|---|---|
| Committed changes, peak rate | 1308.5 /s |
| Changes stored during load | 136036 |
| Excel job | 114823 rows in 155.1 s = **740.3 rows/s** (completed) |
| Poll full scans during load | 11 runs, 113 pages, 11.63–33.95 s (baseline idle 6.51 s) |
| cdms CPU peak / avg, mem peak | 126.7 % / 93.1 %, 179.6 MiB |
| postgres CPU peak / avg, mem peak | 125.0 % / 74.4 %, 324.5 MiB |
| vietful CPU peak / avg, mem peak | 84.6 % / 66.0 %, 132.2 MiB |

Correctness: invariants ✅, vietful_matches ✅, callback_client_matches ✅, excel_matches ✅

### contention — PASS

Hot rows: 300 ev/s on only 50 client products + Vietful products written concurrently by polling, Vietful webhooks and an Excel export of Vietful

| Phase | Target ev/s | Acked ev/s | Requests ok | Retries | 5xx | p50 ms | p95 ms | p99 ms | max ms |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 300 | 293.2 | 1222 | 0 | 0 | 28.6 | 62.1 | 94.2 | 232.1 |

| Metric | Value |
|---|---|
| Committed changes, peak rate | 497.3 /s |
| Changes stored during load | 19441 |
| Excel job | 1003 rows in 1.1 s = **903.5 rows/s** (completed) |
| Poll full scans during load | 23 runs, 11 pages, 0.61–1.8 s (baseline idle 0.46 s) |
| cdms CPU peak / avg, mem peak | 83.1 % / 65.5 %, 58.8 MiB |
| postgres CPU peak / avg, mem peak | 62.0 % / 52.2 %, 93.4 MiB |
| vietful CPU peak / avg, mem peak | 43.6 % / 35.1 %, 58.1 MiB |

Correctness: invariants ✅, vietful_matches ✅, callback_client_matches ✅, excel_matches ✅

## Analysis

**Reading "Acked ev/s" vs "Target".** In every phase *acknowledged == generated* events
(e.g. 9 500 / 9 500 in the 1000 ev/s phase): CDMS kept up completely. The ~3–5 % gap to the
target is the load generator itself (100 ms pacing ticks), not lost or rejected events.

**1. Webhook spikes are absorbed with headroom.**
* Batched (20 ev/request): 1 000 ev/s for 10 s at p95 76 ms / p99 96 ms; CDMS peaked at
  55 % CPU, Postgres at 62 %. The breaking point was **not reached**.
* Unbatched (1 ev/request): 500 req/s at p95 99 ms / p99 150 ms (max 296 ms); CDMS at 83 %
  CPU peak — close to one core, the limit of the single uvicorn process.
  Per-request overhead (HTTP + one transaction per request) dominates: batching gives ~2×
  the throughput at lower latency.

**2. All mechanisms at once: correct, but latency degrades — the single CDMS process is the bottleneck.**
* Peak **1 308 committed changes/s**, 136 k changes during the run (100 k-row Excel +
  7.7 k webhook events + 12.5 k Vietful products churning via polls and Vietful webhooks).
* Webhook latency in the 400 ev/s phase: p50 246 ms, **p95 4.0 s, p99 9.0 s** (vs < 100 ms
  in isolation). Every event was still acknowledged and stored exactly once.
* Excel: 740 rows/s under load (≈ 900–1 200 rows/s alone). Poll full scan of 113 pages:
  11.6–34 s under load vs 6.5 s idle.
* CDMS averaged **93 % CPU** (peak 127 %): one event loop does JSON parsing, normalization,
  hashing and ~3–4 SQL round trips per product for all three mechanisms. Postgres averaged
  74 %, so the database was not the limit.

**3. Hot-row contention is handled without deadlocks.**
* 300 ev/s on 50 products (30 concurrent requests) + polls every 2 s + Vietful webhooks +
  Excel: 0 retries, 0 5xx, p99 94 ms, no deadlock (sorted lock order + per-row locks).
* **715 webhook events were correctly rejected as `STALE`** (concurrent requests overtaking
  each other) and polls also reported STALE items racing Vietful webhooks — the
  out-of-order guard is exercised heavily and the final state still equals the source.
* The Excel export of a Vietful snapshot taken during churn produced 111 `UPDATE`s that
  *regressed* products to older values (Excel rows have no source timestamp and are treated
  as authoritative); the next poll restored them. Correct per the documented semantics, but a
  real weakness (see below).

## What to change next (not implemented)

| Observation | Improvement |
|---|---|
| Single process saturates first (all-concurrent) | Run several uvicorn workers or split API and ingestion workers. The design already allows it: poll runs and Excel jobs are guarded by Postgres advisory locks, webhook registration is idempotent, all state is in the DB. |
| ~3–4 round trips per product | Set-based apply per batch (`INSERT … SELECT FROM unnest(...)`, `SELECT … FOR UPDATE` of all ids at once) for polling pages and Excel chunks. |
| Webhook latency coupled to apply cost | Acknowledge after a durable insert into the inbox and apply asynchronously (still exactly-once; trades read-your-write freshness for latency). |
| Bulk jobs starve webhooks | Lower priority / rate limit for Excel and polling apply (smaller chunks, yield between chunks, separate pool). |
| Stale Excel snapshot regresses newer data | Let an upload carry an "as of" time (form field) and use it as `observed_at`, so the stale guard applies to Excel too. |
| Full scan cost grows with catalogue size | Ask Vietful for an `updatedFrom` filter / `updatedAt` field; until then, scan pages concurrently. |
