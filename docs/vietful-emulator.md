# Emulated Vietful Inventory Service

FastAPI app in `vietful_emulator/` that mirrors the Products subset of the real Vietful API
(`docs/vietful-openapi.json`) closely enough that CDMS code written against it would work
against the real service with only config changes.

## Real-API endpoints

| Method | Path | Behaviour |
|---|---|---|
| POST | `/auth/realms/{realm}/protocol/openid-connect/token` | form: `grant_type` (`client_credentials` / `refresh_token`), `client_id`, `client_secret`, `refresh_token`. Short-lived access tokens (`VIETFUL_ACCESS_TTL`), single-use refresh tokens. |
| GET | `/api/v1/Products` | `Keyword`, `SKUs`, `PartnerSKUs`, `PageIndex` (from 0), `PageSize` (default 10, max 1000). Plain array of `ProductDto`, ordered by `productId`. |
| GET | `/api/v1/Products/{partnerSKU}` | `ProductFullDetailDto` (units with prices/dimensions, barcodes, …). |
| POST | `/api/v1/Products` | array of `CreateProductDto` → array of `{productId, sku, partnerSKU}`. Duplicate SKU → 400. |
| PUT | `/api/v1/Products/{id}` | partial `UpdateProductDto` → 204. |
| PUT | `/api/v1/Products/{id}/activate`, `/de-activate` | → 204. |
| POST | `/api/v1/WebhookSubscribers` | `{"endpoint": url}` → 204. Every product change is pushed to all subscribers. |

All `/api/v1/*` endpoints require `Authorization: Bearer <token>`. Errors use Vietful's
`ExceptionErrorModel` shape: `{"code": "...", "errorMessage": "..."}`.

## Webhook events (assumed format, see step 0 §3.4)

```json
{"eventId": "uuid", "eventType": "product.created|product.updated",
 "occurredAt": "ISO-8601", "data": { /* ProductDto */ }}
```
At-least-once: retried with exponential backoff (max `VIETFUL_WEBHOOK_MAX_ATTEMPTS`) until
2xx, same `eventId` on every retry. `VIETFUL_WEBHOOK_DUP_RATE` re-sends delivered events
on purpose to exercise CDMS idempotency.

## Data generation

- Seeded with `VIETFUL_SEED_PRODUCTS` Faker products (deterministic via `VIETFUL_FAKER_SEED`).
- Background mutator: every `VIETFUL_MUTATE_INTERVAL` s creates `VIETFUL_MUTATE_CREATES`
  products and applies `VIETFUL_MUTATE_UPDATES` random changes (name, color, size,
  description, categories, isActive). A random change can occasionally pick the same value
  again — an event with **no real change**, which CDMS must not store.
- State persisted atomically to `VIETFUL_STATE_FILE` (docker volume), so restarting the
  container keeps the data.

## Control plane (emulator only, not part of Vietful)

| Method | Path | Purpose |
|---|---|---|
| GET | `/_admin/stats` | products count, mutator / fault / webhook stats |
| PUT | `/_admin/faults` | `{"error_rate": 0.3, "latency_ms": 500}` — random 500s / latency on `/api/v1/*` |
| PUT | `/_admin/mutator` | `{"paused": true}`, `interval`, `creates`, `updates` |
| POST | `/_admin/mutate?creates=N&updates=M` | burst of changes now (spike tests) |
| POST | `/_admin/revoke-tokens` | invalidate all tokens → clients must re-authenticate |
| GET | `/_admin/snapshot` | ground truth of all products — **test oracle** for CDMS |

## Quick try

```bash
docker compose up -d --build vietful
TOKEN=$(curl -s -X POST localhost:8001/auth/realms/aad/protocol/openid-connect/token \
  -d grant_type=client_credentials -d client_id=cdms -d client_secret=dev-secret | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
curl -s -H "Authorization: Bearer $TOKEN" "localhost:8001/api/v1/Products?PageIndex=0&PageSize=3" | python3 -m json.tool
make vietful-stats
```
