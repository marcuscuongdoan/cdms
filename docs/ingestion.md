# Ingestion mechanisms

All three mechanisms feed the same idempotent write path (`apply_change` / `apply_batch`,
see `change-database.md`). Delivery is at-least-once everywhere; the apply makes it exactly-once.

## Vietful client (`cdms/app/vietful_client.py`)

* OAuth2 `client_credentials`, token cached until 30 s before expiry, renewed with
  `refresh_token` when possible; on `401` re-authenticates once and retries the request.
* Retries (tenacity, exponential backoff + jitter, `retry.*` in `config.yaml`) on network
  errors, timeouts, `5xx`, `429`. Other `4xx` fail immediately.

## 1. Scheduled polling (`cdms/app/ingestion/polling.py`)

* APScheduler interval job (`polling.interval_seconds`), `max_instances=1`, plus a
  Postgres advisory lock so two runs never overlap. Manual trigger: `POST /admin/poll`.
* Full scan of `GET /api/v1/Products` (`PageIndex` 0..n, stop on a short page) — the API
  has no "updated since" filter.
* **One transaction per page**: apply the page + `sync_checkpoints.last_page = page`.
  Failure mid-scan ⇒ checkpoint stays `running` at the last committed page ⇒ the next
  run resumes from the next page (same `run_id`). `last_error` is recorded in `stats`.
* `observed_at` = time the page request started (out-of-order guard vs. webhooks).
* Items without `productId` are counted as `invalid` and skipped (a bad item must not
  block the scan forever).

## 2. Webhook (`cdms/app/api/webhooks.py`)

`POST /webhooks/products` — one event or an array (max `webhook.max_batch_size`, else 413):

```json
{"eventId": "uuid", "eventType": "product.created|product.updated",
 "occurredAt": "ISO-8601", "data": { "productId": 1, ... }}
```

* Whole request = one transaction; **2xx only after COMMIT**. DB unavailable ⇒ `503`
  (sender retries). Invalid payload ⇒ `422`. Other event types ⇒ `IGNORED_EVENT_TYPE`.
* Response: `{"received": n, "results": [{"eventId", "outcome"}]}` with outcomes
  `NEW | UPDATE | UNCHANGED | STALE | DUPLICATE_EVENT | IGNORED_EVENT_TYPE`.
* At startup CDMS registers `webhook.callback_url` at Vietful
  (`POST /api/v1/WebhookSubscribers`), retrying in the background until Vietful is up.

## 3. Excel upload (`cdms/app/api/uploads.py`, `cdms/app/ingestion/excel.py`)

* `POST /uploads` (multipart field `file`, `.xlsx`, ≤ `excel_upload.max_file_mb`) ⇒ `202`
  with `job_id`. Same file content again ⇒ `200` with the existing job and `"duplicate": true`.
* `GET /uploads/{job_id}` ⇒ status `pending | processing | completed | failed`, `total_rows`,
  `last_row`, `stats` (outcome counts, `invalid_rows`, first 50 row errors). `GET /uploads` lists jobs.
* Format: header row with **all** ProductDto columns (case-insensitive, extra columns
  ignored); booleans `TRUE/FALSE/1/0/yes/no`; `units` `PCS;BOX`; `categories`
  `HOME:Home;ELEC:Electronics` (JSON arrays also accepted).
* Each row is an event `"<sha256>:<row>"`. Rows are applied in chunks
  (`excel_upload.chunk_size`); **chunk + `last_row` commit together**. A crash resumes after
  the last committed row: jobs in `pending`/`processing` are picked up at startup and every
  `resume_interval_seconds`. Invalid rows are skipped and reported, they don't fail the job;
  an unreadable file / missing columns fails the job.
* Excel rows have no source timestamp (`observed_at = NULL`): a manual upload is applied
  as authoritative.

## Operational endpoints

| Endpoint | Purpose |
|---|---|
| `GET /health` | liveness |
| `GET /ready` | DB reachable |
| `GET /admin/status` | products, changes by source/type, poll checkpoint + last result, upload jobs |
| `GET /admin/invariants` | consistency checks (see `change-database.md`) |
| `POST /admin/poll` | run a poll now |
