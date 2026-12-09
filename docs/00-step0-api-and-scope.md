# Step 0 — API study & scope

> Status: **done**. Source: `docs/vietful-openapi.json` (OpenAPI 3.0.4, "VietFul API",
> server `http://ext.stg.vnfai.com`).

## 1. Assignment in one paragraph

Build a prototype **Change Data Management Service (CDMS)** that captures *only changes*
(new products, modified products) of inventory **product** data coming from an
**emulated Vietful Inventory Service**, through three mechanisms — **scheduled polling**,
**webhook callbacks**, **Excel upload via REST** — and stores them in **PostgreSQL**
with **exactly-once** semantics, surviving failures of CDMS, Vietful, the DB and the host.
Everything runs on a single machine in containers and is tested under spike/concurrent load.

## 2. Components (from the assignment diagram)

| Component | Role |
|---|---|
| Emulating Vietful Inventory Service | Fake Products API (Faker data), mutates products over time, OAuth2 token endpoint, webhook subscriber registration, fault injection |
| CDMS | Composite service: polling + webhook + Excel upload → single `apply_change` path |
| Change Database (PostgreSQL) | Product changes + current state + idempotency/checkpoint tables |
| EmulatingCallbackClient | Pushes product events to the CDMS webhook API |
| REST-based Client | Uploads Excel files to CDMS |
| Configuration | Connections, schedules, retry policy (`config.yaml`) |

## 3. Real Vietful API — findings

### 3.1 Endpoints we emulate

| Method | Path | Notes |
|---|---|---|
| POST | `/auth/realms/{realm}/protocol/openid-connect/token` | OAuth2 `client_credentials` (Keycloak). Returns `access_token`, `expires_in`, `refresh_token`, `refresh_expires_in`, `token_type=bearer`. Clients must cache tokens and renew on expiry or `401`. |
| GET | `/api/v1/Products` | Query: `Keyword`, `PartnerSKUs` (comma list), `SKUs` (comma list), `PageIndex` (default **0**), `PageSize` (default **10**). Response: **plain JSON array of `ProductDto`** — no total count, no paging envelope. |
| GET | `/api/v1/Products/{partnerSKU}` | Returns `ProductFullDetailDto`. |
| POST | `/api/v1/Products` | Create (array of `CreateProductDto`) — used by the emulator's own mutator/admin. |
| PUT | `/api/v1/Products/{id}` | Update (`UpdateProductDto`), returns 204. |
| PUT | `/api/v1/Products/{id}/activate`, `/de-activate` | Toggle `isActive`. |
| POST | `/api/v1/WebhookSubscribers` | Body `{ "endpoint": "<url>" }` → 204. One URL for all events. **Payload format of webhook events is not documented.** |

Not emulated (out of scope): units/UOM, barcodes, swap/update partnerSKU, mapping,
categories, inventories, serials, audit, and all non-Products tags.

### 3.2 `ProductDto` (list item) — the snapshot CDMS tracks

| Field | Type |
|---|---|
| `productId` | int32 — **stable business key** |
| `sku` | string? |
| `partnerSKU` | string? — can be changed/swapped in Vietful, so NOT used as key |
| `productName` | string? |
| `assetType` | string? |
| `hasSerial`, `hasExpiration`, `isActive` | bool |
| `color`, `size`, `description` | string? |
| `units` | string[]? |
| `categories` | `[{categoryCode, categoryName}]`? |

`ProductFullDetailDto` (detail) adds e.g. `outboundType`, `isExpiryDate`, `isLotNumber`,
`isTrackingSerial`, `packingNote`, `avatarURL`, `isPhysical`, `units[]` with dimensions and
`costPrice`/`sellingPrice`, `productBundles`, `productBarcodes`, `hsCode`, `countryOfOrigin`, `refCode`.

### 3.3 What the API does NOT have (and design consequences)

| Missing | Consequence for CDMS |
|---|---|
| No `updatedAt` / `createdAt` on products | Change detection = **content hash** of the normalized snapshot vs. the current stored one. No timestamp-based out-of-order check; ordering = commit order in CDMS (per-product row lock). |
| No "updated since" filter on `/Products` | Polling = **full scan** of all pages every run (`PageIndex` 0..n until a page returns fewer than `PageSize` items). Checkpoint stores scan progress (`run_id`, `last_page`) so a crashed scan resumes, not a time cursor. |
| No total count | Stop condition = short/empty page. |
| No delete endpoint | Deletes out of scope; de-activation shows up as an `isActive` change. |
| Webhook payload undocumented | We define it (below) and document it as an assumption. |

Note: `GET /api/v1/Products/inventories` *does* support `FromDate`/`ToDate` and returns
`lastUpdatedDate` with a paged envelope (`totalCount`, `hasNextPage`…) — but that is stock
data, not product master data. Possible extension, out of scope.

### 3.4 Webhook event format (our assumption)

```json
{
  "eventId": "uuid",                 // idempotency key
  "eventType": "product.created | product.updated",
  "occurredAt": "2026-12-09T16:00:00Z",
  "data": { /* ProductDto */ }
}
```
Delivered as a single event or an array of events. CDMS returns 2xx only after commit;
sender retries on non-2xx/timeout (at-least-once).

## 4. Scope decisions

- **Language**: Python 3.12 — FastAPI, psycopg 3, APScheduler, httpx, tenacity, openpyxl, Faker.
- **Tracked snapshot**: `ProductDto` from the list endpoint (cheap: 1 call per page).
  Detail enrichment (`/Products/{partnerSKU}`, N extra calls) = optional flag, off by default.
- **Key**: `productId`.
- **Change** = normalized `ProductDto` whose SHA-256 differs from the current stored version.
  Types: `NEW`, `UPDATE` (+ field-level diff). Snapshot + diff both stored.
- **Exactly-once** = at-least-once delivery + idempotent transactional apply
  (inbox table for event ids + per-product row lock + checkpoint in the same transaction).
- **Auth**: emulator implements a simplified token endpoint; CDMS caches the token and
  re-authenticates on expiry/401.
- **Excel**: one row per product, columns = `ProductDto` fields (`units` / `categories`
  as `;`-separated or JSON cells). Row event id = `sha256(file):row`.
- **Webhook producer**: `EmulatingCallbackClient` (per the diagram). Optional extra:
  emulator registers subscribers via `/WebhookSubscribers` and pushes real events.

## 5. Open questions (documented as assumptions)

1. Webhook payload format — assumed as in §3.4.
2. Tracked fields: list `ProductDto` only, or full detail? — assumed list only.
3. Deletes — not supported by the API; ignored.
4. "Machine hosting CDC" = the machine hosting CDMS.

## 6. Checklist

- [x] Read Products tag in the Vietful spec
- [x] Save spec to `docs/vietful-openapi.json`
- [x] Finalize Product model
- [x] Record assumptions
