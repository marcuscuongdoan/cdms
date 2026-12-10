# Demo script (~10 minutes)

## Before the demo

```bash
docker compose down -v                 # clean state
make up                                # postgres, vietful :8001, cdms :8000
sleep 20 && make status                # first poll has loaded ~1000 Vietful products
```
Have open: this repo, `docs/architecture.md`, a terminal, and optionally
`.failure-runs/report.md` / `load/results/report.md` from earlier runs.

## 1. Problem and architecture (1 min)

* Goal: store **only changes** of Vietful product data from three mechanisms, exactly once,
  correct under failures. Show the component diagram in `docs/architecture.md`.
* Key point: three inputs → **one idempotent write path** → Postgres.

## 2. It runs (1.5 min)

```bash
make status        # products, changes by source/type, poll checkpoint
make vietful-stats # emulator keeps creating/modifying products
docker compose exec postgres psql -U cdms -c \
  "SELECT version, change_type, source, diff FROM product_changes
   WHERE product_id = (SELECT product_id FROM product_changes WHERE version > 1 LIMIT 1)
   ORDER BY version"
```
Point out: version chain, field-level `diff`, which mechanism stored each version.

## 3. The three mechanisms (2 min)

```bash
CB_DURATION=15 make clients   # webhook events; JSON summary incl. dup:DUPLICATE_EVENT
make excel ROWS=2000          # generate + upload the SAME file twice -> 2nd: "duplicate": true
make status                   # changes_by_source: polling / webhook / excel
```

## 4. Exactly-once by hand (2 min)

```bash
E='{"eventId":"demo-1","eventType":"product.updated","occurredAt":"2030-01-01T00:00:00Z",
    "data":{"productId":9000001,"sku":"D1","partnerSKU":"D1","productName":"Demo","assetType":"Goods",
    "hasSerial":false,"hasExpiration":false,"color":"red","size":"M","description":"x",
    "isActive":true,"units":["PCS"],"categories":[]}}'
curl -s -XPOST localhost:8000/webhooks/products -H 'content-type: application/json' -d "$E"   # NEW
curl -s -XPOST localhost:8000/webhooks/products -H 'content-type: application/json' -d "$E"   # DUPLICATE_EVENT
curl -s -XPOST localhost:8000/webhooks/products -H 'content-type: application/json' \
  -d "${E/demo-1/demo-2}"                                                                     # UNCHANGED
curl -s -XPOST localhost:8000/webhooks/products -H 'content-type: application/json' \
  -d "$(echo "${E/demo-1/demo-3}" | sed 's/2030-01-01/2029-01-01/; s/"red"/"blue"/')"         # STALE (older)
make invariants                                                                               # ok: true
```

## 5. Failure live (2 min)

```bash
CB_DURATION=60 make clients &      # load in the background
sleep 10; docker compose kill cdms; sleep 8; docker compose start cdms
wait                               # client summary: retries > 0, gave_up 0
make poll && make invariants       # ok: true
```
Then show `.failure-runs/report.md`: 5 scenarios (CDMS, Postgres, Vietful, token revocation,
whole host) with a poll run and an Excel job *in flight* when the fault hit — all PASS against
independent ground truth (`docs/failure-tests.md`).

## 6. Load, lessons, status (1.5 min)

* `docs/load-tests.md`: 1 000 ev/s spike at p95 76 ms; all three mechanisms at once → 1 308
  changes/s, correct, but single-process bottleneck (p99 9 s) → proposed fixes.
* `docs/lessons-learned.md`: API reality changed the design; "test the tests".
* `docs/feature-status.md`: what is done and what is not.
