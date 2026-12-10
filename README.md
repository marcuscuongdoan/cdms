# CDMS — Change Data Management Service

Prototype for the kSynerX assignment: a service that stores **only changes** (new products,
modified products) of inventory **product** data coming from an emulated **Vietful Inventory
Service**, through three mechanisms — **scheduled polling**, **webhook callbacks** and
**Excel upload via REST** — into **PostgreSQL**, **exactly once**, and correctly under
failures of CDMS, Vietful, the database and the host.

```mermaid
flowchart LR
    CB["EmulatingCallbackClient"] -- webhook events --> WH
    XL["REST client (.xlsx)"] --> UP
    V["Emulated Vietful<br/>Products API + OAuth2"] -- webhook events --> WH
    PO -- "GET /api/v1/Products" --> V
    subgraph CDMS
        WH["webhook API"] --> AC
        UP["upload API → Excel worker"] --> AC
        PO["poller (full scan)"] --> AC
        AC["apply_change<br/>(one idempotent write path)"]
    end
    AC --> DB[("PostgreSQL<br/>Change Database")]
```

Everything is Python 3.12 (FastAPI, psycopg 3, APScheduler, Faker) and runs on one machine
with Docker Compose. Design: [docs/architecture.md](docs/architecture.md).

## Quick start

Requirements: Docker with Compose v2, `make`, Python 3.9+ on the host (only for the
failure/load harnesses).

```bash
make up                 # postgres, vietful (:8001), cdms (:8000); copies .env.example -> .env
make status             # products, changes by source/type, poll checkpoint, upload jobs
make clients            # EmulatingCallbackClient: 20 ev/s for 30 s   (make spike: up to 500 ev/s)
make excel ROWS=5000    # generate an .xlsx and upload it twice (2nd upload is deduplicated)
make invariants         # consistency check of the Change Database
```

| Endpoint (CDMS :8000) | Purpose |
|---|---|
| `POST /webhooks/products` | one event or an array: `{eventId, eventType, occurredAt, data: ProductDto}` |
| `POST /uploads`, `GET /uploads/{id}` | Excel upload (multipart `file`) → background job + status |
| `GET /admin/status`, `GET /admin/invariants`, `POST /admin/poll` | operations |
| `GET /health`, `GET /ready` | liveness / database readiness |

## How exactly-once works (short)

* All three mechanisms call **one function**, `apply_change`, inside a transaction.
* A **change** = the normalized product's SHA-256 differs from the current version
  (Vietful products have no `updatedAt`). Stored as a new version with a field-level diff.
* **Idempotency**: webhook `eventId` / Excel `file:row` go into an inbox table with a unique
  key; re-deliveries become `DUPLICATE_EVENT`, re-reads become `UNCHANGED`.
* **Ordering**: a per-product row lock serializes writers; an older `observed_at` is
  rejected as `STALE`.
* **Progress commits with data**: poll checkpoint page / Excel `last_row` / webhook 2xx happen
  only with (or after) the data commit, so a crash anywhere means "roll back and redo".

Details: [docs/change-database.md](docs/change-database.md),
[docs/ingestion.md](docs/ingestion.md).

## Results

**Tests:** `make test-docker` runs 69 automated tests (unit, emulator, Postgres
integration incl. concurrency/rollback/redelivery, clients end-to-end).

**Failures** ([docs/failure-tests.md](docs/failure-tests.md)) — `make failure-tests`.
Under load from all three mechanisms, with a poll run and an Excel job in flight:

| Fault | Result |
|---|---|
| CDMS `SIGKILL` ×2 | PASS |
| Postgres `SIGKILL`, 25 s down | PASS |
| Vietful 50 % 5xx + latency, then `SIGKILL` | PASS |
| All OAuth tokens revoked ×3 | PASS |
| Whole host crash (all containers killed) | PASS |

PASS = invariants hold, CDMS equals Vietful's snapshot, CDMS equals the callback client's
final state with inbox rows = acknowledged events, and the Excel job produced exactly the
expected outcome counts (e.g. 39 582 NEW / 3 998 UPDATE / 1 970 UNCHANGED / 418 invalid).

**Load** ([docs/load-tests.md](docs/load-tests.md)) — `make load-tests`. All scenarios pass
the same correctness checks with 0 retries / 0 5xx:

| Scenario | Result |
|---|---|
| Webhook spike, batches of 20 | 1 000 ev/s, p95 76 ms |
| Webhook spike, 1 event/request | 500 req/s, p95 99 ms |
| Webhooks + polling (11k products churning) + 100k-row Excel at once | 1 308 changes/s peak, correct; webhook p99 9 s — single CDMS process is the bottleneck |
| 300 ev/s on 50 hot products + all sources | no deadlocks, 715 out-of-order events rejected as STALE |

## Assignment requirements → where

| Requirement | Where |
|---|---|
| Emulate Vietful Inventory Service (its API) | `vietful_emulator/`, [docs/vietful-emulator.md](docs/vietful-emulator.md), spec in `docs/vietful-openapi.json` |
| PostgreSQL | `cdms/app/db/migrations/001_init.sql` |
| Polling on schedule, webhook callbacks, Excel upload via REST | `cdms/app/ingestion/`, `cdms/app/api/`, [docs/ingestion.md](docs/ingestion.md) |
| Fake data with Faker; product data | `vietful_emulator/app/store.py`, `clients/fake_products.py` |
| Backend in Python / Go / Java | Python 3.12 |
| Single machine, containerized | `docker-compose.yml` |
| Exactly-once, no old / duplicated data | [docs/change-database.md](docs/change-database.md), `tests/integration/test_apply_change.py` |
| Works under failures of CDMS, Vietful, DB, host | [docs/failure-tests.md](docs/failure-tests.md) |
| Spike and concurrent tests | [docs/load-tests.md](docs/load-tests.md) |
| Docs in markdown, lessons learned, done / not done, open source used | `docs/`, [lessons-learned](docs/lessons-learned.md), [feature-status](docs/feature-status.md), [third-party](docs/third-party.md) |
| Demo | [docs/demo.md](docs/demo.md) |

## Repository layout

```
vietful_emulator/   emulated Vietful Products API (FastAPI + Faker)
cdms/app/
  api/              webhook + Excel upload endpoints
  ingestion/        polling (resumable full scan), Excel jobs (chunked, resumable)
  core/             apply_change (exactly-once write path), normalize/hash/diff
  db/               migrations, runner, pool, tx helpers, invariant checks
  vietful_client.py OAuth2 + retrying client for Vietful
clients/            EmulatingCallbackClient, Excel generator, upload client
tests/              unit, emulator, integration, clients, failure harness (tests/failure)
load/               load harness
docs/               design, results, lessons learned, demo
config.yaml         connections, schedules, retry policy
```

## Documentation

1. [Step 0 — Vietful API study & scope](docs/00-step0-api-and-scope.md)
2. [Architecture](docs/architecture.md)
3. [Vietful emulator](docs/vietful-emulator.md)
4. [Change Database & exactly-once apply](docs/change-database.md)
5. [Ingestion: polling, webhook, Excel](docs/ingestion.md)
6. [Emulating clients](docs/clients.md)
7. [Failure tests](docs/failure-tests.md)
8. [Load tests](docs/load-tests.md)
9. [Lessons learned](docs/lessons-learned.md)
10. [Feature status — done / not done](docs/feature-status.md)
11. [Open-source libraries](docs/third-party.md)
12. [Demo script](docs/demo.md)
