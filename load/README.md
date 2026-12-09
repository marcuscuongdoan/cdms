# Load / spike tests

`run_load.py` — spike & concurrent-ingestion scenarios with metrics and correctness checks.
See [docs/load-tests.md](../docs/load-tests.md).

```bash
make load-tests                     # all scenarios -> load/results/report.md
make load SCENARIO=webhook-spike    # one scenario
```
