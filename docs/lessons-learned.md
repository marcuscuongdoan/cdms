# Lessons learned

## Design

1. **Read the real API before designing.** The plan assumed products had an `updatedAt` and
   that the list endpoint could filter by update time. The Vietful spec has neither. That
   single finding changed the design: polling became a resumable *full scan*, change
   detection became a *content hash*, and out-of-order protection needed a different time
   source (`observed_at`).

2. **"Exactly-once" is a property of the effect, not of delivery.** Every channel is
   at-least-once (webhook retries, poll re-scans, Excel resume). Correctness comes from an
   idempotent apply plus *where the commit point is*: the checkpoint / `last_row` / inbox row
   commits in the same transaction as the data, and a webhook is acknowledged only after that
   commit. Once this was in place, every failure scenario reduced to "roll back and redo".

3. **Defining "a change" precisely is half the work.** Without normalization the same product
   looked different across sources (category order, `""` vs `null`, extra fields from the API,
   Excel numbers as floats). Edge cases worth a test: A → B → A *is* a change; a mutation that
   picks the same value is *not*.

4. **Multiple sources need an ordering rule.** Polling, Vietful webhooks and client webhooks
   race on the same rows. The `observed_at` guard rejected 715 out-of-order events in the
   contention test. Excel rows carry no source time, so a stale Excel export *did* overwrite
   newer data (111 rows) until the next poll — a real weakness found by testing, with a
   proposed fix (upload with an "as of" timestamp).

5. **Let the database enforce invariants too.** Unique `(product_id, version)`, NEW ⇔ v1,
   "an UPDATE must change the hash", plus a consistent lock order. They never fired in tests —
   which is the point; they turn a silent logic bug into a loud error.

## Testing

6. **Test the tests.** The first failure-test run passed all five scenarios, but the
   timestamps showed the 6 000-row Excel job had finished ~14 s *before* the fault and poll
   scans were too short to be hit: the resume paths had not been exercised at all. The harness
   was changed to wait (via SQL) until a poll run and an Excel job are demonstrably in flight
   before injecting the fault, and to report what was hit.

7. **Evidence must be sampled at the right moment.** The in-flight report then showed
   impossible values (Excel at row 0 although the harness had waited for row > 0): the monitor
   used its last background sample, which could be up to 28 s old while Docker commands were
   busy. Fix: take a synchronous snapshot right before the fault.

8. **Correctness needs an independent oracle.** Each test compares CDMS with ground truth it
   did not compute itself: Vietful's `/_admin/snapshot`, the callback client's final model,
   and the Excel generator's expected outcome counts. "No errors in the logs" would not have
   proven anything.

9. **Simulate crashes realistically.** `SIGKILL` (not graceful stop), Postgres killed
   mid-transaction, the whole stack killed at once, faults injected *under load*. Docker
   restart policies ignore manual kills, so the harness restarts services explicitly.

## Performance

10. **Measure before optimizing.** Webhook spikes up to 1 000 ev/s were absorbed easily; the
    bottleneck only appeared with all three mechanisms at once — a single CDMS process at
    ~93 % CPU (Postgres at 74 %), webhook p99 rising from < 100 ms to 9 s while staying
    correct. Next steps follow from the numbers: more worker processes (already safe thanks to
    advisory locks and DB-only state), set-based SQL per batch, and decoupling webhook
    acknowledgement from apply.

11. **Batching is the cheapest throughput win.** 20 events per webhook request gave ~2× the
    throughput of 1 event per request at lower latency.

## Tooling pitfalls hit along the way

* A class method named `list` shadowed the built-in inside the class body, so a later
  annotation `-> list[ProductRecord]` failed at import time.
* An attribute named `_stop` on a `threading.Thread` subclass overrode a private method used
  by `join()` — `'Event' object is not callable`.
* `docker compose run --build` does not exist on older Compose versions; `VAR=x cmd1 && cmd2`
  in a Makefile only sets `VAR` for `cmd1`.
* Mapping batch results back by `eventId` breaks when one batch contains the same event twice;
  map by position.
