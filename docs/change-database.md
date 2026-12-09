# Change Database & exactly-once apply

All three ingestion mechanisms (polling, webhook, Excel) end in **one function**:
`cdms/app/core/apply_change.py::apply_change(conn, product, source, event_id, observed_at)`,
executed inside a transaction owned by the caller.

## Schema (`cdms/app/db/migrations/001_init.sql`)

| Table | Purpose |
|---|---|
| `products_current` | latest normalized snapshot per `product_id` + `content_hash`, `version`, `observed_at` |
| `product_changes` | **the change log** — only `NEW` (v1) and `UPDATE` (v2..n) rows, full snapshot + field diff, source + event id |
| `ingest_inbox` | `(source, event_id)` primary key → each webhook event / Excel row processed at most once |
| `sync_checkpoints` | polling run progress (`run_id`, `last_page`) |
| `upload_jobs` | Excel file jobs, `file_sha256` unique, resumable by `last_row` |

DB constraints guard correctness even if application logic had a bug:
`UNIQUE(product_id, version)`, `NEW ⇔ version 1 ⇔ prev_hash IS NULL`,
`prev_hash <> content_hash` (an UPDATE must actually change something).

Migrations are applied at CDMS start (`app/db/migrate.py`), under a Postgres advisory lock,
after waiting for the database to become reachable.

## What counts as a change

`normalize()` (`app/core/hashing.py`) keeps only the `ProductDto` fields, trims strings,
treats `""` as null, sorts `units` and `categories`; then SHA-256 of canonical JSON.
So key order, list order, whitespace and extra/untracked fields never create a change.
A → B → A is stored as two UPDATEs (A again is a real change relative to B).

## apply_change algorithm

1. `event_id` given → `INSERT INTO ingest_inbox … ON CONFLICT DO NOTHING`; conflict ⇒ `DUPLICATE_EVENT`.
   A concurrent duplicate waits on the unique index until the first transaction ends.
2. `INSERT INTO products_current … ON CONFLICT DO NOTHING` → inserted ⇒ `NEW` (v1).
3. else `SELECT … FOR UPDATE` (per-product row lock serializes every writer):
   * `observed_at` older than stored ⇒ `STALE` (out-of-order delivery, skipped)
   * same hash ⇒ `UNCHANGED` (only `observed_at` advanced)
   * different hash ⇒ `UPDATE` (version+1, diff)

`apply_batch()` applies many items in one transaction **sorted by productId** so concurrent
batches take row locks in the same order — no deadlocks between mechanisms.

### `observed_at` (out-of-order guard)

Vietful products have no `updatedAt`, so CDMS uses the best available source time:
polling = time the page request was *started*; webhook = event `occurredAt`;
Excel = `None` (a manual upload is treated as authoritative). A poll that read a page
before a change but commits after the change's webhook is therefore rejected as STALE.
Assumption: CDMS and Vietful clocks are reasonably in sync (same machine in this prototype).

## Why this is exactly-once

* Delivery is **at-least-once** everywhere (webhook retries, poll re-scans, Excel resume).
* Apply is **idempotent**: duplicates end as `DUPLICATE_EVENT` or `UNCHANGED`, never as a row.
* Everything (inbox row, current state, change row, checkpoint) commits **atomically**.
  If CDMS / DB / host dies before COMMIT, nothing is stored and the input is re-delivered;
  after COMMIT, re-delivery is a no-op.

## Invariants (`app/db/invariants.py`, `GET /admin/invariants`, `make invariants`)

| Check | Meaning if violated |
|---|---|
| `consecutive_duplicate` | two consecutive versions with identical content (duplicate stored) |
| `broken_chain` | `prev_hash` ≠ hash of the previous version (lost/forked history) |
| `version_gap` | versions are not exactly 1..n |
| `current_mismatch` | `products_current` ≠ latest change |
| `event_multiple_changes` | one event id produced more than one change |

Integration tests (`tests/integration/test_apply_change.py`) cover new/unchanged/update,
A→B→A, noise-only differences, duplicate events, stale events, rollback-then-redelivery,
30 concurrent identical inserts, 20 concurrent redeliveries, 150 mixed concurrent writers,
opposite-order batches (deadlock), and DB-level constraint enforcement.
