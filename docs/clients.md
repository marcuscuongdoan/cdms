# Emulating clients (`clients/`)

Run inside the compose network via the `callback-client` image (profile `clients`), or
locally with `pip install -r clients/requirements.txt`.

## EmulatingCallbackClient — `callback_client.py`

Pushes `product.created` / `product.updated` events to `POST /webhooks/products`.

| Option | Default | Meaning |
|---|---|---|
| `--rate`, `--duration` | 20 ev/s, 30 s | constant load |
| `--phases` | – | load shape `rate:seconds,...`, e.g. `10:15,500:10,10:15` (spike) |
| `--batch-size` | 1 | events per request (≤ CDMS `webhook.max_batch_size`) |
| `--concurrency` | 20 | max in-flight requests |
| `--dup-rate` | 0.05 | share of acknowledged requests re-sent on purpose |
| `--update-ratio` | 0.6 | share of events that modify an existing product |
| `--id-start`, `--id-count` | 1 000 000, 5 000 | product id universe (kept apart from Vietful's ids) |

* Requests failing with network errors / timeouts / 5xx / 429 are retried with backoff and
  the **same payload and eventIds** (at-least-once). Other 4xx are counted as rejected.
* Concurrent requests can arrive out of order; CDMS answers `STALE` for an older event.
* Output: JSON with request stats, outcome counts (`dup:*` = deliberate re-sends, must all
  be `dup:DUPLICATE_EVENT`), latency p50/p95/p99.

```bash
make clients                                   # 20 ev/s for 30 s
CB_RATE=200 CB_DURATION=60 make clients
make spike                                     # 10 -> 500 -> 10 ev/s, batches of 20
```

## Excel generator — `gen_excel.py`

Writes an `.xlsx` in the CDMS format and prints the expected outcomes for an empty CDMS.

| Option | Default | Meaning |
|---|---|---|
| `--rows` | 1000 | new products (ids from `--id-start`, default 2 000 000) |
| `--from-vietful URL` | – | export the emulator's current products instead (`/_admin/snapshot`) |
| `--dup-rate` | 0.05 | products repeated identically later (→ `UNCHANGED`) |
| `--change-rate` | 0.1 | products repeated later with one real change (→ `UPDATE`) |
| `--invalid-rate` | 0.01 | rows broken on purpose (→ `invalid_rows`) |

## REST upload client — `excel_upload_client.py`

Uploads files (retrying on network errors / 5xx — safe because CDMS dedupes by content),
waits for each job (tolerates CDMS restarts while waiting) and prints the job results.

```bash
make excel ROWS=5000        # generate + upload the same file twice (2nd => duplicate: true)
make excel-vietful          # Vietful snapshot as Excel: mostly UNCHANGED after a poll
```

## Tests

`tests/clients/test_clients_unit.py` (event model, retry keeps eventIds, Excel compatibility)
and `tests/integration/test_clients_e2e.py` (generated Excel → exact expected outcomes;
callback spike with 30 % re-sends → no duplicates stored, invariants hold).
