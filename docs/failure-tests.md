# Failure tests

Requirement: _"CDMS should work correctly under failures of CDMS, Vietful, databases, and
machine hosting CDC"_ — with exactly-once storage (no old data, no duplicates).

The harness `tests/failure/run_failures.py` (host Python 3.9+, stdlib only, drives
`docker compose`) runs every scenario on a **fresh stack** under **load from all three
mechanisms at once**, injects the fault mid-flight, recovers, and verifies the result.

```bash
make failure-tests                        # all scenarios (~15 min; resets the stack: down -v!)
make failure SCENARIO=kill-postgres       # one scenario
python3 tests/failure/run_failures.py --list
```

Output: `.failure-runs/<scenario>/result.json` (all details) and `.failure-runs/report.md`.

## Load during every scenario

| Source                  | Load                                                                                                      |
| ----------------------- | --------------------------------------------------------------------------------------------------------- |
| Vietful emulator        | mutator every 1 s: 2 new + 5 modified products → CDMS polling (full scan) and Vietful → CDMS webhooks     |
| EmulatingCallbackClient | 40 events/s for 90 s, batches of 5, 10 concurrent requests, 10 % deliberate re-sends, up to 40 retries    |
| Excel                   | 40 000 generated products (+ duplicate, changed and invalid rows) uploaded via REST (~30 s of processing) |

The fault is injected only once the harness has **confirmed** (via SQL) that the Excel job is
`processing` with committed rows and — in every scenario except `vietful-failures` — that a
poll run is mid-scan (Vietful latency is raised to 700 ms/page so a scan takes several seconds).
A monitor samples `sync_checkpoints` / `upload_jobs` every second; the report shows what was in
flight when the fault hit and whether exactly that poll run / Excel job completed afterwards.

## Scenarios

| Scenario           | Fault                                                                 | What must happen                                                                                                                      |
| ------------------ | --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `kill-cdms`        | `SIGKILL` CDMS twice, 8 s down each                                   | uncommitted work rolls back; poll resumes from its checkpoint page; Excel job resumes after `last_row`; clients retry (same eventIds) |
| `kill-postgres`    | `SIGKILL` Postgres, 25 s down                                         | webhooks answer 503 → clients retry; poll/Excel interrupted and resumed; pool replaces dead connections                               |
| `vietful-failures` | 50 % 5xx + 300 ms latency for 20 s, then Vietful `SIGKILL` 20 s       | client retries/backoff; scan resumes; Vietful webhook subscription survives the restart                                               |
| `revoke-tokens`    | all OAuth tokens revoked 3×                                           | client re-authenticates on 401 transparently                                                                                          |
| `host-crash`       | Postgres + Vietful + CDMS all `SIGKILL`ed, 15 s down, `compose up -d` | state survives in volumes; everything resumes; external clients keep retrying                                                         |

## Verification (after load stops, retries drain and a fresh full poll ran)

| Check                 | Meaning                                                                                                                                                                                                  |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **invariants**        | `GET /admin/invariants` ok: no consecutive duplicate, no version gap, no broken hash chain, current = last change, ≤ 1 change per event                                                                  |
| **= Vietful**         | every product in Vietful's `/_admin/snapshot` exists in `products_current` with the same normalized content hash                                                                                         |
| **= callback client** | every client product's latest state equals CDMS; client gave up on nothing; inbox rows for client events == acknowledged events (each exactly once); every deliberate re-send answered `DUPLICATE_EVENT` |
| **Excel**             | job `completed` and outcome counts exactly equal the generator's expectation (`NEW`, `UPDATE`, `UNCHANGED`, `invalid_rows`) — i.e. no row applied twice or lost across the crash                         |

## Robustness changes made for these scenarios

- CDMS pool validates connections on checkout (`check_connection`) and keeps reconnecting
  while Postgres is down.
- Vietful emulator persists webhook subscribers (a restarted Vietful keeps pushing events).
- The first harness version injected faults 20 s into the load. The Excel job (6 000 rows)
  had already finished by then (~6 s) and poll scans take ~1 s every 30 s, so the resume
  paths were **not actually exercised** although every check passed. The harness now waits
  until both are in flight and reports it (column "In flight when fault hit").
- The final verification polls twice: the first may only finish a run interrupted by the
  fault (resumed mid-scan); the second is a fresh full scan after all changes stopped.

## Results

### Run 1 — first harness version (resume paths NOT exercised, see above)

Proves webhook retry/redelivery under CDMS, DB, Vietful and host failures; Excel and poll
were not in flight when the faults hit.

Generated 2026-12-10 00:33:03

| Scenario         | Faults                                                                | Invariants | = Vietful | = Callback client                         | Excel | Result |
| ---------------- | --------------------------------------------------------------------- | ---------- | --------- | ----------------------------------------- | ----- | ------ |
| kill-cdms        | cdms SIGKILL, down 8s, restarted; cdms SIGKILL, down 8s, restarted    | ✅         | ✅ 1073   | ✅ 800 products, 2888 events, 141 retries | ✅    | PASS   |
| kill-postgres    | postgres SIGKILL, down 25s, restarted                                 | ✅         | ✅ 1149   | ✅ 800 products, 2888 events, 20 retries  | ✅    | PASS   |
| vietful-failures | vietful 50% 5xx + 300ms for 20s; vietful SIGKILL, down 20s, restarted | ✅         | ✅ 1091   | ✅ 800 products, 2884 events, 0 retries   | ✅    | PASS   |
| revoke-tokens    | all OAuth tokens revoked 3x, 10s apart                                | ✅         | ✅ 1149   | ✅ 800 products, 2904 events, 0 retries   | ✅    | PASS   |
| host-crash       | all service containers SIGKILL, down 15s, `compose up -d`             | ✅         | ✅ 1068   | ✅ 800 products, 2876 events, 87 retries  | ✅    | PASS   |

### Run 2 — faults hit an in-flight poll run and Excel job

Note: three "in flight" cells show impossible values (Excel `row 0/-1` in kill-cdms, poll
`page -1` in kill-postgres and host-crash) although the harness had confirmed `last_row > 0`
and `last_page >= 1` before the fault: the column came from a background monitor sample that
could be seconds old. The harness now takes a synchronous snapshot right before the fault
(`snapshot_now()`); the PASS results are unaffected.

Generated 2026-12-10 00:59:16

| Scenario         | Faults                                                                | In flight when fault hit                                                                           | Invariants | = Vietful | = Callback client                         | Excel | Result |
| ---------------- | --------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- | ---------- | --------- | ----------------------------------------- | ----- | ------ |
| kill-cdms        | cdms SIGKILL, down 8s, restarted; cdms SIGKILL, down 8s, restarted    | poll run at page 2 → completed after fault<br>Excel job at row 0/-1 → completed after fault        | ✅         | ✅ 1084   | ✅ 800 products, 3528 events, 138 retries | ✅    | PASS   |
| kill-postgres    | postgres SIGKILL, down 25s, restarted                                 | poll run at page -1 → completed after fault<br>Excel job at row 2001/45968 → completed after fault | ✅         | ✅ 1185   | ✅ 800 products, 3472 events, 20 retries  | ✅    | PASS   |
| vietful-failures | vietful 50% 5xx + 300ms for 20s; vietful SIGKILL, down 20s, restarted | poll run at page 4 → completed after fault<br>Excel job at row 501/45968 → completed after fault   | ✅         | ✅ 1096   | ✅ 800 products, 3512 events, 0 retries   | ✅    | PASS   |
| revoke-tokens    | all OAuth tokens revoked 3x, 10s apart                                | poll run at page 0 → completed after fault<br>Excel job at row 2501/45968 → completed after fault  | ✅         | ✅ 1181   | ✅ 800 products, 3520 events, 0 retries   | ✅    | PASS   |
| host-crash       | all service containers SIGKILL, down 15s, `compose up -d`             | poll run at page -1 → completed after fault<br>Excel job at row 1501/45968 → completed after fault | ✅         | ✅ 1077   | ✅ 800 products, 3516 events, 84 retries  | ✅    | PASS   |
