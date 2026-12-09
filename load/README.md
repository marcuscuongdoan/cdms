# Load / spike tests (step 7)

Planned: Locust or k6 scenarios
- webhook spike 10 -> 1000 req/s
- concurrent: polling + webhook + large Excel upload
- after each run: invariant SQL checks (no duplicate changes, no double-processed events)
