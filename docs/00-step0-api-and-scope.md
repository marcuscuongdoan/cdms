# Step 0 — API study & scope

> Status: **draft**. Items marked `TODO(verify)` must be confirmed against the real
> Vietful docs at <https://ext.stg.vnfai.com/doc/index.html#tag/Products>
> (the page is a JS-rendered OpenAPI viewer — open it in a browser, or export the
> OpenAPI JSON it loads and save it as `docs/vietful-openapi.json`).

## 1. Assignment in one paragraph

Build a prototype **Change Data Management Service (CDMS)** that captures *only changes*
(new products, modified products) of inventory **product** data coming from an
**emulated Vietful Inventory Service**, through three mechanisms — **scheduled polling**,
**webhook callbacks**, **Excel upload via REST** — and stores them in **PostgreSQL**
with **exactly-once** semantics, surviving failures of CDMS, Vietful, the DB and the host.
Everything runs on a single machine in containers, and is tested under spike/concurrent load.

## 2. Components (from the assignment diagram)

| Component | Role |
|---|---|
| Emulating Vietful Inventory Service | Fake Products API (Faker data), mutates products over time, supports fault injection |
| CDMS | Composite service: polling + webhook + Excel upload → single `apply_change` path |
| Change Database (PostgreSQL) | Stores product changes + current state + idempotency/checkpoint tables |
| EmulatingCallbackClient | Pushes product data to the CDMS webhook API |
| REST-based Client | Uploads Excel files to CDMS |
| Configuration | Connections, schedules, retry policy (`config.yaml`) |

## 3. Vietful Products API — what we emulate

Only the subset CDMS needs:

| Method | Path | Purpose | Status |
|---|---|---|---|
| GET | `/products` | list products, paginated, filter by update time | TODO(verify) exact path, param names |
| GET | `/products/{id}` | product detail | TODO(verify) |

Pagination / filter params (assumed, to verify): `page`, `limit` (or `pageSize`),
`updatedFrom` / `updatedTo`. Auth (assumed): API key / bearer header — emulator will
accept a static token from config.

### Product model (working assumption)

| Field | Type | Notes |
|---|---|---|
| `id` | string | Vietful product id — business key in CDMS. TODO(verify) name (`id` / `productId`) |
| `sku` | string | TODO(verify) |
| `name` | string | |
| `barcode` | string? | TODO(verify) |
| `category` | string? | TODO(verify) |
| `price` | decimal | TODO(verify) |
| `quantity` / stock fields | int | TODO(verify) — may be per-warehouse |
| `unit`, `weight`, dimensions | ... | TODO(verify) |
| `createdAt` | datetime | |
| `updatedAt` | datetime | **required** for polling cursor & out-of-order detection |

Rule: the emulator mirrors the real field names exactly once verified; CDMS treats the
product payload as JSON and only relies on `id` + `updatedAt`.

## 4. Scope decisions

- **Language**: Python 3.12 — FastAPI, psycopg 3, APScheduler, openpyxl, Faker.
- **In scope**: Products only; create + update. Polling, webhook, Excel upload.
- **Out of scope (initially)**: delete detection (Vietful may not expose deletes),
  other Vietful resources (orders, warehouses…), UI, auth beyond a static token.
- **"Change" definition**: a product payload whose normalized content hash differs from
  the current stored version *and* whose `updatedAt` is not older than the current one.
- **Exactly-once** = at-least-once delivery + idempotent, transactional apply
  (inbox table + row lock + checkpoint in the same transaction).

## 5. Open questions (ask kSynerX or document as assumptions)

1. Webhook producer: only `EmulatingCallbackClient`, or should the emulated Vietful also
   send webhooks on product change? *Assumption: the client, per the diagram.*
2. Store full snapshot, field-level diff, or both? *Assumption: both.*
3. Does Vietful expose deletes/soft-deletes for products? *Assumption: no.*
4. Excel format: same columns as the Product model? *Assumption: yes, one row per product.*
5. "Machine hosting CDC" = the machine hosting CDMS. *Assumption.*

## 6. Step 0 checklist

- [ ] Open Products tag in Vietful docs, fill in endpoints/params/auth above
- [ ] Save OpenAPI spec to `docs/vietful-openapi.json`
- [ ] Finalize Product model table (remove all `TODO(verify)`)
- [ ] Send open questions / record assumptions
