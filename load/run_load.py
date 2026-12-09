#!/usr/bin/env python3
"""Spike & concurrent-load test harness for CDMS (host Python 3.9+, stdlib only).

    python3 load/run_load.py                    # all scenarios (~12 min, resets the stack!)
    python3 load/run_load.py webhook-spike      # one scenario
    python3 load/run_load.py --list

Each scenario starts from a fresh stack, drives one or more ingestion mechanisms at once,
measures throughput / latency / resource usage, then runs the same correctness checks as
the failure tests (invariants, CDMS == Vietful, CDMS == callback client, Excel outcomes).
Results: load/results/<scenario>/result.json and load/results/report.md
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "failure"))
import run_failures as rf  # noqa: E402  (shared docker/http/psql helpers + correctness checks)

RESULTS = ROOT / "load" / "results"
CDMS, VIETFUL = rf.CDMS, rf.VIETFUL
CB_NAME, XL_NAME = rf.CB_NAME, rf.XL_NAME
log = rf.log

SCENARIOS: dict[str, dict] = {
    "webhook-spike": {
        "desc": "Webhook spike 10 → 200 → 500 → 1000 → 10 ev/s, batches of 20",
        "cb": {"phases": "10:10,200:10,500:10,1000:10,10:10", "batch": 20, "concurrency": 20, "ids": 5000},
    },
    "webhook-spike-small-requests": {
        "desc": "Request-rate spike: 1 event per request, 10 → 100 → 250 → 500 → 10 req/s",
        "cb": {"phases": "10:10,100:10,250:10,500:10,10:10", "batch": 1, "concurrency": 50, "ids": 5000},
    },
    "all-concurrent": {
        "desc": "All three mechanisms at once: webhook spike + 10k-product Vietful churning "
                "(polls every 5 s + Vietful webhooks) + 100k-row Excel upload",
        "cb": {"phases": "20:15,400:20,20:25", "batch": 20, "concurrency": 20, "ids": 5000},
        "vietful": {"bulk": 10000, "interval": 0.5, "creates": 10, "updates": 50},
        "poll_every": 5,
        "excel": {"rows": 100000},
    },
    "contention": {
        "desc": "Hot rows: 300 ev/s on only 50 client products + Vietful products written "
                "concurrently by polling, Vietful webhooks and an Excel export of Vietful",
        "cb": {"phases": "300:40", "batch": 10, "concurrency": 30, "ids": 50},
        "vietful": {"bulk": 0, "interval": 0.2, "creates": 0, "updates": 50},
        "poll_every": 2,
        "excel": {"from_vietful": True, "delay": 10},
    },
}


# ------------------------------------------------------------------ samplers
class Sampler(threading.Thread):
    """Every ~2 s: committed changes / inbox rows (SQL) and CPU / memory per container."""

    def __init__(self):
        super().__init__(daemon=True)
        self.db, self.res, self._halt = [], {}, threading.Event()

    def run(self) -> None:
        while not self._halt.is_set():
            t = time.time()
            try:
                (c, i), = rf.psql("SELECT (SELECT count(*) FROM product_changes), (SELECT count(*) FROM ingest_inbox)")
                self.db.append((t, int(c), int(i)))
            except Exception:  # noqa: BLE001
                pass
            try:
                out = rf.sh("docker", "stats", "--no-stream", "--format",
                            "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}", capture=True)
                for line in out.strip().splitlines():
                    name, cpu, mem = line.split("\t")
                    svc = next((s for s in ("cdms", "postgres", "vietful") if re.search(rf"-{s}-\d+$", name)), None)
                    if not svc:
                        continue
                    r = self.res.setdefault(svc, {"cpu_peak_pct": 0.0, "mem_peak_mib": 0.0, "cpu": []})
                    cpu_v = float(cpu.rstrip("%") or 0)
                    r["cpu_peak_pct"] = max(r["cpu_peak_pct"], cpu_v)
                    r["cpu"].append(cpu_v)
                    r["mem_peak_mib"] = max(r["mem_peak_mib"], _mib(mem.split("/")[0].strip()))
            except Exception:  # noqa: BLE001
                pass
            self._halt.wait(max(0.0, 2.0 - (time.time() - t)))

    def stop(self) -> dict:
        self._halt.set()
        self.join(timeout=15)
        rates = [((c2 - c1) / (t2 - t1)) for (t1, c1, _), (t2, c2, _) in zip(self.db, self.db[1:]) if t2 > t1]
        resources = {k: {"cpu_peak_pct": round(v["cpu_peak_pct"], 1),
                         "cpu_avg_pct": round(sum(v["cpu"]) / len(v["cpu"]), 1) if v["cpu"] else None,
                         "mem_peak_mib": round(v["mem_peak_mib"], 1)} for k, v in self.res.items()}
        return {"changes_per_s_peak": round(max(rates), 1) if rates else None,
                "changes_total": self.db[-1][1] if self.db else None,
                "inbox_total": self.db[-1][2] if self.db else None,
                "resources": resources}


def _mib(s: str) -> float:
    m = re.match(r"([\d.]+)\s*([KMG]i?B|B)", s)
    if not m:
        return 0.0
    v, u = float(m.group(1)), m.group(2)
    return v / 1024 / 1024 if u == "B" else v / 1024 if u.startswith("K") else v * 1024 if u.startswith("G") else v


class Poller(threading.Thread):
    """Triggers POST /admin/poll every N s; records duration of runs that actually ran."""

    def __init__(self, every: float):
        super().__init__(daemon=True)
        self.every, self.runs, self._halt = every, [], threading.Event()

    def run(self) -> None:
        while not self._halt.is_set():
            t = time.time()
            code, res = rf.http("POST", f"{CDMS}/admin/poll", timeout=600)
            if code == 200 and res and "run_id" in res and "error" not in res:
                self.runs.append({"seconds": round(time.time() - t, 2), "pages": res.get("pages"),
                                  "new": res.get("NEW", 0), "update": res.get("UPDATE", 0),
                                  "stale": res.get("STALE", 0)})
            self._halt.wait(max(0.0, self.every - (time.time() - t)))

    def stop(self) -> list[dict]:
        self._halt.set()
        self.join(timeout=620)
        return self.runs


# ------------------------------------------------------------------ scenario
def run_scenario(name: str) -> dict:
    sc = SCENARIOS[name]
    run_dir = RESULTS / name
    out = f"{run_dir}:/out"
    log(f"===== {name}: {sc['desc']}")
    t0 = time.time()
    rf.reset(run_dir)
    http_pause = {"paused": True}
    rf.http("PUT", f"{VIETFUL}/_admin/mutator", http_pause)

    v = sc.get("vietful")
    if v and v.get("bulk"):
        log(f"setup: +{v['bulk']} Vietful products, initial poll")
        rf.http("POST", f"{VIETFUL}/_admin/mutate?creates={v['bulk']}&updates=0", timeout=300)
        _wait_vietful_webhooks_drained()  # the bulk create pushes one webhook per product
    rf.wait_for("initial full poll", lambda: _poll_ok(), timeout=600, every=3)
    t_scan0 = time.time()
    first_scan = _poll_ok()
    baseline_scan = {"seconds": round(time.time() - t_scan0, 2), "pages": first_scan and first_scan.get("pages")}

    xl = sc.get("excel")
    if xl and not xl.get("from_vietful"):
        log(f"setup: generating {xl['rows']} Excel rows")
        rf.compose("run", "--rm", "-v", out, "callback-client", "sh", "-c",
                   f"python gen_excel.py --out /out/products.xlsx --rows {xl['rows']} > /out/excel_expected.json",
                   capture=True)

    sampler = Sampler()
    sampler.start()
    if v:
        rf.http("PUT", f"{VIETFUL}/_admin/mutator",
                {"paused": False, "interval": v["interval"], "creates": v["creates"], "updates": v["updates"]})
    poller = Poller(sc["poll_every"]) if sc.get("poll_every") else None
    if poller:
        poller.start()

    cb = sc["cb"]
    log(f"load: callback client phases {cb['phases']} (batch {cb['batch']})")
    rf.compose("run", "-d", "--name", CB_NAME, "-v", out, "callback-client",
               "python", "callback_client.py", "--phases", cb["phases"], "--batch-size", str(cb["batch"]),
               "--concurrency", str(cb["concurrency"]), "--dup-rate", "0.05", "--id-count", str(cb["ids"]),
               "--max-retries", "40", "--final-state-file", "/out/callback_state.json", capture=True)
    if xl:
        time.sleep(xl.get("delay", 5))
        if xl.get("from_vietful"):
            cmd = ("python gen_excel.py --out /out/products.xlsx --from-vietful http://vietful:8001 "
                   "--change-rate 0 --dup-rate 0 --invalid-rate 0 > /out/excel_expected.json && ")
        else:
            cmd = ""
        log("load: Excel upload")
        rf.compose("run", "-d", "--name", XL_NAME, "-v", out, "callback-client", "sh", "-c",
                   cmd + "python excel_upload_client.py /out/products.xlsx --timeout 1800 > /out/excel_result.json",
                   capture=True)

    rf.sh("docker", "wait", CB_NAME, capture=True)
    log("load: callback client finished")
    if xl:
        rf.sh("docker", "wait", XL_NAME, capture=True)
        log("load: Excel job finished")
    if v:
        rf.http("PUT", f"{VIETFUL}/_admin/mutator", http_pause)
    poll_runs = poller.stop() if poller else []
    metrics = sampler.stop()
    (run_dir / "callback_summary.json").write_text(rf.sh("docker", "logs", CB_NAME, capture=True))

    log("settle: final polls")
    time.sleep(5)
    rf.wait_for("poll run to complete", _poll_ok, timeout=600, every=3)
    rf.wait_for("a fresh full poll", _poll_ok, timeout=600, every=3)
    checks = rf.verify(run_dir)
    if xl and xl.get("from_vietful"):
        # a stale Vietful export has no fixed expectation: it only has to complete
        ex = checks["excel_matches"]
        try:
            job = json.loads((run_dir / "excel_result.json").read_text())[0]
            checks["excel_matches"] = {"ok": job.get("status") == "completed", "status": job.get("status"),
                                       "stats": {k: v for k, v in (job.get("stats") or {}).items() if k != "errors"},
                                       "note": "export of a changing source: outcomes not predetermined"}
        except (OSError, ValueError, IndexError):
            checks["excel_matches"] = ex
    elif not xl:
        checks.pop("excel_matches", None)
    rf.rm_containers()

    summary = json.loads((run_dir / "callback_summary.json").read_text())
    excel_perf = _excel_perf(run_dir) if xl else None
    ok = all(c["ok"] for c in checks.values())
    result = {"scenario": name, "description": sc["desc"], "ok": ok, "callback": summary,
              "excel": excel_perf, "poll_runs": poll_runs, "baseline_full_scan": baseline_scan,
              "metrics": metrics, "checks": checks, "duration_s": round(time.time() - t0)}
    (run_dir / "result.json").write_text(json.dumps(result, indent=2, default=str))
    log(f"===== {name}: {'PASS' if ok else 'FAIL'}")
    return result


def _wait_vietful_webhooks_drained(timeout: float = 600) -> None:
    """Wait until Vietful's webhook dispatcher stops making progress (queue drained)."""
    deadline, last, stable = time.time() + timeout, -1, 0
    while time.time() < deadline and stable < 4:
        _, st = rf.http("GET", f"{VIETFUL}/_admin/stats")
        w = (st or {}).get("webhooks", {})
        cur = w.get("delivered", 0) + w.get("dropped", 0)
        stable = stable + 1 if cur == last else 0
        last = cur
        time.sleep(1)
    log(f"setup: Vietful webhooks drained ({last} delivered/dropped)")


def _poll_ok():
    code, res = rf.http("POST", f"{CDMS}/admin/poll", timeout=600)
    return res if code == 200 and res and "run_id" in res and "error" not in res else None


def _excel_perf(run_dir: Path) -> dict | None:
    try:
        job = json.loads((run_dir / "excel_result.json").read_text())[0]
    except (OSError, ValueError, IndexError):
        return None
    from datetime import datetime
    t1 = datetime.fromisoformat(job["created_at"].replace("Z", "+00:00"))
    t2 = datetime.fromisoformat(job["updated_at"].replace("Z", "+00:00"))
    secs = max((t2 - t1).total_seconds(), 0.001)
    rows = job.get("total_rows") or 0
    return {"rows": rows, "seconds": round(secs, 1), "rows_per_s": round(rows / secs, 1), "status": job.get("status")}


# ------------------------------------------------------------------ report
def write_report(results: list[dict]) -> Path:
    L = ["# Load test report", "", f"Generated {time.strftime('%Y-%m-%d %H:%M:%S')}", ""]
    mark = lambda ok: "✅" if ok else "❌"  # noqa: E731
    for r in results:
        L += [f"## {r['scenario']} — {'PASS' if r.get('ok') else 'FAIL'}", "", r.get("description", ""), ""]
        if "error" in r:
            L += [f"Harness error: `{r['error']}`", ""]
            continue
        L += ["| Phase | Target ev/s | Acked ev/s | Requests ok | Retries | 5xx | p50 ms | p95 ms | p99 ms | max ms |",
              "|---|---|---|---|---|---|---|---|---|---|"]
        for i, p in enumerate(r["callback"].get("phases", [])):
            lat = p.get("latency_ms", {})
            s5 = sum(v for k, v in p.items() if k.startswith("status_5"))
            L.append(f"| {i + 1} | {p['target_eps']:g} | {p['acked_eps']:g} | {p.get('requests_ok', 0)} | "
                     f"{p.get('retries', 0)} | {s5} | {lat.get('p50')} | {lat.get('p95')} | {lat.get('p99')} | {lat.get('max')} |")
        m = r["metrics"]
        L += ["", "| Metric | Value |", "|---|---|",
              f"| Committed changes, peak rate | {m.get('changes_per_s_peak')} /s |",
              f"| Changes stored during load | {m.get('changes_total')} |"]
        if r.get("excel"):
            e = r["excel"]
            L.append(f"| Excel job | {e['rows']} rows in {e['seconds']} s = **{e['rows_per_s']} rows/s** ({e['status']}) |")
        if r.get("poll_runs"):
            secs = [x["seconds"] for x in r["poll_runs"]]
            L.append(f"| Poll full scans during load | {len(secs)} runs, {r['poll_runs'][0].get('pages')} pages, "
                     f"{min(secs)}–{max(secs)} s (baseline idle {r['baseline_full_scan']['seconds']} s) |")
        for svc, v in sorted(m.get("resources", {}).items()):
            L.append(f"| {svc} CPU peak / avg, mem peak | {v['cpu_peak_pct']} % / {v['cpu_avg_pct']} %, "
                     f"{v['mem_peak_mib']} MiB |")
        L += ["", "Correctness: " + ", ".join(f"{k} {mark(c['ok'])}" for k, c in r["checks"].items()), ""]
    path = RESULTS / "report.md"
    path.write_text("\n".join(L) + "\n")
    return path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenarios", nargs="*")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if args.list:
        for k, sc in SCENARIOS.items():
            print(f"{k:30} {sc['desc']}")
        return 0
    names = args.scenarios or list(SCENARIOS)
    unknown = [n for n in names if n not in SCENARIOS]
    if unknown:
        ap.error(f"unknown scenario(s): {unknown}")
    RESULTS.mkdir(parents=True, exist_ok=True)
    results = []
    try:
        for n in names:
            try:
                results.append(run_scenario(n))
            except Exception as e:  # noqa: BLE001
                log(f"===== {n}: ERROR {type(e).__name__}: {e}")
                results.append({"scenario": n, "ok": False, "error": f"{type(e).__name__}: {e}"})
    finally:
        rf.rm_containers()
    print(write_report(results).read_text())
    return 0 if all(r.get("ok") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
