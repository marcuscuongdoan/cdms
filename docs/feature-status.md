# Feature status

| Feature | Status |
|---|---|
| Step 0 — API study & scope | done (see `00-step0-api-and-scope.md`) |
| Step 1 — Repo skeleton + Docker Compose | done |
| Vietful emulator (Faker store, OAuth2, mutator, fault injection, webhook push, admin) | done — tests in `tests/vietful/` (see `vietful-emulator.md`) |
| DB schema + `apply_change` + invariants | done — tests in `tests/integration/` (see `change-database.md`) |
| Polling ingestion (full scan, per-page checkpoint, resume, OAuth + retry) | done — `tests/integration/test_polling.py` |
| Webhook ingestion (single/batch, 2xx after commit, Vietful registration) | done — `tests/integration/test_api.py` |
| Excel upload ingestion (dedupe by file hash, chunked, resumable) | done — `test_api.py`, `test_excel_resume.py`, `unit/test_excel_parse.py` |
| Emulating clients (callback client with rate/spike/dup/retry, Excel generator, upload client) | done — `tests/clients/`, `tests/integration/test_clients_e2e.py` (see `clients.md`) |
| Failure tests (kill CDMS / Postgres / Vietful, token revocation, whole-host crash, under load) | harness done — results pending (see `failure-tests.md`) |
| Spike / concurrent load tests (webhook spikes, all mechanisms at once, hot-row contention) | done — all scenarios pass correctness checks; numbers and analysis in `load-tests.md` |

## Not implemented / limitations

| Item | Note |
|---|---|
| Product detail enrichment (`GET /Products/{partnerSKU}`) | only `ProductDto` from the list endpoint is tracked |
| Product deletes | Vietful API has no delete; de-activation is captured as an `isActive` change |
| Webhook signature (HMAC) | not implemented; webhook endpoint is unauthenticated |
| Partial Excel updates | every row must contain all ProductDto columns |
