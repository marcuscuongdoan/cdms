# CDMS — Change Data Management Service (kSynerX assignment)

Prototype service that captures **only changes** of inventory product data from an
emulated Vietful Inventory Service via **scheduled polling**, **webhooks** and **Excel
upload**, stored in PostgreSQL with **exactly-once** (idempotent) semantics.

## Layout

```
vietful_emulator/   Emulated Vietful Products API (FastAPI + Faker)
cdms/app/
  api/              webhook + Excel upload endpoints
  ingestion/        polling job, Excel processing
  core/             apply_change (single idempotent write path), hashing
  db/migrations/    SQL schema
clients/            EmulatingCallbackClient, Excel generator + upload client
tests/              unit / integration / failure scenarios
load/               spike & concurrency tests
docs/               design docs, feature status, third-party libraries
config.yaml         connections, schedules, retry policy
```

## Run

```bash
cp .env.example .env
docker compose up -d --build        # postgres, vietful (:8001), cdms (:8000)
curl localhost:8000/health
curl -s localhost:8000/admin/status | python3 -m json.tool      # products, changes, poll checkpoint
curl -s -F file=@products.xlsx localhost:8000/uploads          # Excel upload -> job_id
make clients        # webhook events (make spike for a 500 ev/s burst)
make excel          # generate + upload an Excel file
```

## Tests

```bash
make test-docker      # unit + emulator + Postgres integration tests
make invariants       # consistency check of a running CDMS
```

## Docs

- [Step 0 — API study & scope](docs/00-step0-api-and-scope.md)
- [Vietful emulator](docs/vietful-emulator.md)
- [Change Database & exactly-once apply](docs/change-database.md)
- [Ingestion: polling, webhook, Excel](docs/ingestion.md)
- [Emulating clients](docs/clients.md)
- [Failure tests](docs/failure-tests.md)
- [Load tests: spikes & concurrency](docs/load-tests.md)
- [Feature status](docs/feature-status.md)
- [Third-party libraries](docs/third-party.md)
