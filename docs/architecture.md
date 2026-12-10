# Architecture

## Components

```mermaid
flowchart LR
    subgraph clients["Emulating clients (other machines)"]
        CB["EmulatingCallbackClient<br/>callback_client.py"]
        XL["REST-based client<br/>gen_excel.py + excel_upload_client.py"]
    end

    V["Emulated Vietful Inventory Service<br/>Products API · OAuth2 · webhook push<br/>(FastAPI + Faker, :8001)"]

    subgraph cdms["CDMS (FastAPI, single process, :8000)"]
        WH["POST /webhooks/products"]
        UP["POST /uploads"]
        PO["Poller<br/>(APScheduler, full scan)"]
        XW["Excel worker<br/>(chunked, resumable)"]
        AC["apply_change / apply_batch<br/>single idempotent write path"]
    end

    DB[("PostgreSQL 16<br/>Change Database")]
    CFG["config.yaml<br/>connections, schedules, retry"]

    CB -- "product events (at-least-once)" --> WH
    V -- "product events (at-least-once)" --> WH
    XL -- ".xlsx" --> UP --> XW
    PO -- "GET /api/v1/Products<br/>Bearer token" --> V
    WH --> AC
    XW --> AC
    PO --> AC
    AC --> DB
    CFG -.-> cdms
```

All services run on one machine with Docker Compose (`docker-compose.yml`): `postgres`,
`vietful`, `cdms`, plus the client image (`--profile clients`) and a test runner
(`--profile test`). State lives only in Postgres and Docker volumes, so any container can be
killed and restarted.

| Directory | Contents |
|---|---|
| `vietful_emulator/` | Products API mirroring the real Vietful spec (`docs/vietful-openapi.json`), OAuth2 token endpoint, Faker store + mutator, webhook dispatcher, fault injection and `/_admin` control plane |
| `cdms/app/core/` | `hashing.py` (normalize, hash, diff), `apply_change.py` (exactly-once apply) |
| `cdms/app/ingestion/` | `polling.py` (resumable full scan), `excel.py` (parsing + resumable jobs) |
| `cdms/app/api/` | webhook and upload endpoints |
| `cdms/app/db/` | migrations, runner, pool, transaction helpers, invariant checks |
| `cdms/app/vietful_client.py` | OAuth2 token cache/refresh, retries with backoff |
| `clients/` | emulating clients |
| `tests/`, `load/` | unit/integration tests, failure harness, load harness |

## One write path

Every mechanism turns its input into `ChangeInput(product, event_id, observed_at)` and calls
`apply_batch` inside a transaction it owns:

| Mechanism | event_id (idempotency key) | observed_at (ordering) | Transaction = |
|---|---|---|---|
| Polling | – (re-reading a page is harmless) | time the page request started | one page + checkpoint `last_page` |
| Webhook | `eventId` | `occurredAt` | one HTTP request (2xx only after commit) |
| Excel | `<file sha256>:<row>` | – (upload is authoritative) | one chunk + job `last_row` |

```mermaid
sequenceDiagram
    participant S as Sender (Vietful / client)
    participant W as CDMS webhook
    participant P as Postgres
    S->>W: POST event (eventId E)
    W->>P: BEGIN
    W->>P: INSERT ingest_inbox (webhook, E) ON CONFLICT DO NOTHING
    alt already there
        W-->>S: 200 DUPLICATE_EVENT (nothing stored)
    else new event
        W->>P: INSERT products_current ON CONFLICT DO NOTHING
        alt inserted
            W->>P: INSERT product_changes (NEW, v1)
        else exists
            W->>P: SELECT … FOR UPDATE (row lock)
            Note over W,P: older observed_at → STALE<br/>same hash → UNCHANGED<br/>different hash → UPDATE v+1 + diff
        end
        W->>P: COMMIT
        W-->>S: 200 NEW / UPDATE / UNCHANGED / STALE
    end
    Note over S,W: crash or error before COMMIT → nothing stored,<br/>sender retries the same eventId
```

## Key design decisions

| Decision | Why |
|---|---|
| Exactly-once = at-least-once delivery + idempotent, transactional apply | True exactly-once delivery is impossible across process/network failures; making the *effect* exactly-once is achievable and testable |
| Progress (checkpoint, `last_row`) committed in the same transaction as the data | Crash at any point either keeps both or neither: resume never skips or re-applies |
| Change = normalized content hash differs from the current version | Vietful products have no `updatedAt`; normalization removes false changes (order, whitespace, untracked fields) |
| `observed_at` stale guard | Three sources race on the same products; an older reading must never overwrite a newer one |
| Key = `productId` (not `partnerSKU`) | Vietful can swap/update partner SKUs |
| Per-product row lock + batches sorted by productId | Serializes writers per product, no deadlocks between batches |
| DB constraints (`UNIQUE(product_id, version)`, NEW ⇔ v1, UPDATE must change hash) | Safety net if application logic were wrong |
| Postgres advisory locks for poll runs and Excel jobs | One active poll / one worker per job, even with several CDMS processes |
| All state in Postgres; services stateless | Kill-anything recovery; horizontal scaling possible later |

Details: [change-database.md](change-database.md) · [ingestion.md](ingestion.md) ·
[vietful-emulator.md](vietful-emulator.md) · [clients.md](clients.md)
