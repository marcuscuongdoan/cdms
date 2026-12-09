#!/usr/bin/env python3
"""Failure-injection test harness for CDMS (runs on the host, Python 3.9+ stdlib only).

    python3 tests/failure/run_failures.py                 # all scenarios
    python3 tests/failure/run_failures.py kill-cdms       # one scenario
    python3 tests/failure/run_failures.py --list

Each scenario:
  1. reset: `docker compose down -v` + `up -d --build` (fresh DB, fresh Vietful)
  2. load: Vietful mutator at high speed (polling + Vietful webhooks), the
     EmulatingCallbackClient pushing webhook events with re-sends, and a large Excel upload
  3. inject the fault in the middle of the load, then recover
  4. settle: stop changes, let retries finish, run a final poll
  5. verify the four correctness properties:
       a. /admin/invariants ok            (no duplicate / gap / broken chain / mismatch)
       b. CDMS == Vietful snapshot        (every Vietful product, by normalized content hash)
       c. CDMS == callback client state   (latest state of every client product) and every
                                           acknowledged event is in the inbox
       d. Excel job completed with exactly the expected outcomes
Results: .failure-runs/<scenario>/ and .failure-runs/report.md
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cdms"))
from app.core.hashing import hash_normalized, normalize  # noqa: E402  (pure stdlib module)

CDMS = os.getenv("CDMS_URL", "http://localhost:8000")
VIETFUL = os.getenv("VIETFUL_URL", "http://localhost:8001")
RUNS = ROOT / ".failure-runs"
CLIENT_ID_MIN, EXCEL_ID_MIN = 1_000_000, 2_000_000
CB_NAME, XL_NAME = "cdms-ft-callback", "cdms-ft-excel"


# ------------------------------------------------------------------ helpers
def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sh(*args: str, check: bool = True, capture: bool = False) -> str:
    r = subprocess.run(list(args), cwd=ROOT, text=True,
                       stdout=subprocess.PIPE if capture else None,
                       stderr=subprocess.STDOUT if capture else None)
    if check and r.returncode != 0:
        raise RuntimeError(f"command failed ({r.returncode}): {' '.join(args)}\n{r.stdout or ''}")
    return r.stdout or ""


def compose(*args: str, **kw) -> str:
    return sh("docker", "compose", "--profile", "clients", *args, **kw)


def http(method: str, url: str, body: dict | None = None, timeout: float = 30) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
        return 0, None


def wait_for(desc: str, fn, timeout: float = 180, every: float = 1.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = fn()
        if v:
            return v
        time.sleep(every)
    raise TimeoutError(f"timed out waiting for {desc}")


def psql(sql: str) -> list[list[str]]:
    out = compose("exec", "-T", "postgres", "psql", "-U", "cdms", "-d", "cdms", "-At", "-F", "\t", "-c", sql,
                  capture=True)
    return [line.split("\t") for line in out.strip().splitlines() if line]


def wait_ready() -> None:
    wait_for("CDMS /ready", lambda: http("GET", f"{CDMS}/ready")[0] == 200)
    wait_for("Vietful /health", lambda: http("GET", f"{VIETFUL}/health")[0] == 200)


def rm_containers() -> None:
    sh("docker", "rm", "-f", CB_NAME, XL_NAME, check=False, capture=True)


# ------------------------------------------------------------------ in-flight evidence
class Monitor(threading.Thread):
    """Samples poll checkpoint + upload job state every second (psql fails while DB is down: skipped)."""

    def __init__(self, path: Path):
        super().__init__(daemon=True)
        self.path, self.samples, self._halt = path, [], threading.Event()

    def run(self) -> None:
        while not self._halt.is_set():
            try:
                cp = psql("SELECT run_id, status, last_page FROM sync_checkpoints WHERE source = 'vietful_products'")
                jobs = psql("SELECT job_id, status, last_row, coalesce(total_rows, -1) FROM upload_jobs")
                self.samples.append({"t": time.time(), "poll": cp[0] if cp else None, "jobs": jobs})
            except Exception:  # noqa: BLE001 — DB or CDMS down
                pass
            self._halt.wait(1.0)

    def stop(self) -> list[dict]:
        self._halt.set()
        self.join(timeout=10)
        self.path.write_text("\n".join(json.dumps(x) for x in self.samples))
        return self.samples


def snapshot_now() -> dict:
    """Exact poll/job state taken synchronously right before the fault (monitor samples lag)."""
    cp = psql("SELECT run_id, status, last_page FROM sync_checkpoints WHERE source = 'vietful_products'")
    jobs = psql("SELECT job_id, status, last_row, coalesce(total_rows, -1) FROM upload_jobs")
    return {"t": time.time(), "poll": cp[0] if cp else None, "jobs": jobs}


def evidence(samples: list[dict], at_fault: dict) -> dict:
    """Was a poll run / the Excel job in flight when the fault hit, and did it later complete?"""
    after = [x for x in samples if x["t"] > at_fault["t"]]
    out: dict = {"poll": None, "excel": None}
    if at_fault["poll"] and at_fault["poll"][1] == "running":
        run_id, _, page = at_fault["poll"]
        done = any(x["poll"] and x["poll"][0] == run_id and x["poll"][1] == "completed" for x in after)
        out["poll"] = {"run_id": run_id, "last_page_at_fault": int(page), "completed_after_fault": done}
    for job_id, status, last_row, total in at_fault["jobs"]:
        if status in ("pending", "processing"):
            done = any(j[0] == job_id and j[1] == "completed" for x in after for j in x["jobs"])
            out["excel"] = {"job_id": job_id, "last_row_at_fault": int(last_row),
                            "total_rows": int(total), "completed_after_fault": done}
    return out


def begin_slow_poll() -> None:
    """Make a poll run take several seconds and start it, so the fault hits it mid-scan."""
    http("PUT", f"{VIETFUL}/_admin/faults", {"latency_ms": 700})
    threading.Thread(target=http, args=("POST", f"{CDMS}/admin/poll"), kwargs={"timeout": 600},
                     daemon=True).start()

    def mid_scan():
        cp = psql("SELECT status, last_page FROM sync_checkpoints WHERE source = 'vietful_products'")
        return cp and cp[0][0] == "running" and int(cp[0][1]) >= 1
    wait_for("poll run in progress", mid_scan, timeout=60, every=0.5)


def end_slow_poll() -> None:
    http("PUT", f"{VIETFUL}/_admin/faults", {"latency_ms": 0})


# ------------------------------------------------------------------ phases
def reset(run_dir: Path) -> None:
    log("reset: compose down -v / up -d --build")
    rm_containers()
    compose("down", "-v", "--remove-orphans", check=False, capture=True)
    sh("cp", "-n", ".env.example", ".env", check=False)
    compose("build", capture=True)
    sh("docker", "compose", "up", "-d", capture=True)
    wait_ready()
    run_dir.mkdir(parents=True, exist_ok=True)
    for f in run_dir.glob("*"):
        f.unlink()


def start_load(run_dir: Path, cfg: dict, slow_poll: bool) -> None:
    out = f"{run_dir}:/out"
    log(f"load: generating {cfg['excel_rows']} Excel rows")
    compose("run", "--rm", "-v", out, "callback-client", "sh", "-c",
            f"python gen_excel.py --out /out/products.xlsx --rows {cfg['excel_rows']} > /out/excel_expected.json",
            capture=True)
    log("load: vietful mutator fast + callback client")
    http("PUT", f"{VIETFUL}/_admin/mutator", {"paused": False, "interval": 1, "creates": 2, "updates": 5})
    compose("run", "-d", "--name", CB_NAME, "-v", out, "callback-client",
            "python", "callback_client.py", "--rate", str(cfg["cb_rate"]), "--duration", str(cfg["cb_duration"]),
            "--batch-size", "5", "--concurrency", "10", "--dup-rate", "0.1", "--id-count", "800",
            "--max-retries", "40", "--final-state-file", "/out/callback_state.json", capture=True)
    time.sleep(10)
    log("load: Excel upload")
    compose("run", "-d", "--name", XL_NAME, "-v", out, "callback-client", "sh", "-c",
            "python excel_upload_client.py /out/products.xlsx --timeout 900 > /out/excel_result.json",
            capture=True)

    def excel_processing():
        j = psql("SELECT status, last_row FROM upload_jobs")
        return j and j[0][0] == "processing" and int(j[0][1]) > 0
    wait_for("Excel job processing", excel_processing, timeout=120, every=0.5)
    if slow_poll:
        log("load: slow poll run started (Vietful latency 700 ms/page)")
        begin_slow_poll()


def settle(run_dir: Path) -> dict:
    log("settle: waiting for clients to finish")
    for name in (CB_NAME, XL_NAME):
        sh("docker", "wait", name, capture=True)
    (run_dir / "callback_summary.json").write_text(sh("docker", "logs", CB_NAME, capture=True))
    (run_dir / "excel_container.log").write_text(sh("docker", "logs", XL_NAME, capture=True))
    http("PUT", f"{VIETFUL}/_admin/mutator", {"paused": True})
    wait_ready()
    time.sleep(5)  # let Vietful's webhook retries drain

    def final_poll():
        code, res = http("POST", f"{CDMS}/admin/poll", timeout=300)
        return res if code == 200 and res and "run_id" in res and "error" not in res else None
    # 1st poll may just finish a run interrupted by the fault (resumes mid-scan);
    # 2nd is guaranteed to be a fresh FULL scan taken after all changes stopped.
    log("settle: final polls")
    first = wait_for("poll run to complete", final_poll, timeout=300, every=3)
    second = wait_for("a fresh full poll", final_poll, timeout=300, every=3)
    return {"first": first, "fresh_full_scan": second}


def verify(run_dir: Path) -> dict:
    checks: dict[str, dict] = {}

    code, inv = http("GET", f"{CDMS}/admin/invariants")
    checks["invariants"] = {"ok": code == 200 and bool(inv and inv["ok"]), "detail": inv}

    current = {int(pid): h for pid, h in psql("SELECT product_id, content_hash FROM products_current")}

    _, snapshot = http("GET", f"{VIETFUL}/_admin/snapshot", timeout=60)
    snapshot = snapshot or []
    missing = [p["productId"] for p in snapshot if p["productId"] not in current]
    differ = [p["productId"] for p in snapshot
              if p["productId"] in current and current[p["productId"]] != hash_normalized(normalize(p))]
    checks["vietful_matches"] = {"ok": bool(snapshot) and not missing and not differ,
                                 "products": len(snapshot), "missing": missing[:20], "different": differ[:20]}

    state_file = run_dir / "callback_state.json"
    cb_state = json.loads(state_file.read_text()) if state_file.exists() else []
    cb_missing = [p["productId"] for p in cb_state if p["productId"] not in current]
    cb_differ = [p["productId"] for p in cb_state
                 if p["productId"] in current and current[p["productId"]] != hash_normalized(normalize(p))]
    try:
        summary = json.loads((run_dir / "callback_summary.json").read_text())
    except (OSError, ValueError):
        summary = {}
    stats = summary.get("stats", {})
    acked = stats.get("events_sent", 0)
    inbox = int(psql(f"SELECT count(*) FROM ingest_inbox WHERE source = 'webhook' "
                     f"AND product_id >= {CLIENT_ID_MIN} AND product_id < {EXCEL_ID_MIN}")[0][0])
    dup_outcomes = {k: v for k, v in summary.get("outcomes", {}).items() if k.startswith("dup:")}
    checks["callback_client_matches"] = {
        "ok": bool(cb_state) and not cb_missing and not cb_differ and stats.get("gave_up", 0) == 0
              and inbox == acked and set(dup_outcomes) <= {"dup:DUPLICATE_EVENT"},
        "products": len(cb_state), "missing": cb_missing[:20], "different": cb_differ[:20],
        "acked_events": acked, "inbox_rows": inbox, "gave_up": stats.get("gave_up", 0),
        "retries": stats.get("retries", 0), "dup_outcomes": dup_outcomes, "client_stats": stats}

    try:
        expected = json.loads((run_dir / "excel_expected.json").read_text())["expected"]["outcomes_on_empty_cdms"]
        job = json.loads((run_dir / "excel_result.json").read_text())[0]
        got = {k: (job.get("stats") or {}).get(k, 0) for k in expected}
        checks["excel_matches"] = {"ok": job.get("status") == "completed" and got == expected,
                                   "status": job.get("status"), "expected": expected, "got": got}
    except (OSError, ValueError, KeyError, IndexError) as e:
        checks["excel_matches"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return checks


# ------------------------------------------------------------------ faults
def fault_kill_cdms() -> list[str]:
    notes = []
    for i in range(2):
        log(f"FAULT: kill -9 cdms (#{i + 1})")
        compose("kill", "cdms", capture=True)
        time.sleep(8)
        compose("start", "cdms", capture=True)
        notes.append("cdms SIGKILL, down 8s, restarted")
        time.sleep(15)
    return notes


def fault_kill_postgres() -> list[str]:
    log("FAULT: kill -9 postgres, down 25s")
    compose("kill", "postgres", capture=True)
    time.sleep(25)
    compose("start", "postgres", capture=True)
    return ["postgres SIGKILL, down 25s, restarted"]


def fault_vietful() -> list[str]:
    log("FAULT: vietful 50% errors + 300ms latency for 20s")
    http("PUT", f"{VIETFUL}/_admin/faults", {"error_rate": 0.5, "latency_ms": 300})
    time.sleep(20)
    http("PUT", f"{VIETFUL}/_admin/faults", {"error_rate": 0.0, "latency_ms": 0})
    log("FAULT: kill -9 vietful, down 20s")
    compose("kill", "vietful", capture=True)
    time.sleep(20)
    compose("start", "vietful", capture=True)
    return ["vietful 50% 5xx + 300ms for 20s", "vietful SIGKILL, down 20s, restarted"]


def fault_revoke_tokens() -> list[str]:
    for _ in range(3):
        log("FAULT: revoke all Vietful tokens")
        http("POST", f"{VIETFUL}/_admin/revoke-tokens")
        time.sleep(10)
    return ["all OAuth tokens revoked 3x, 10s apart"]


def fault_host_crash() -> list[str]:
    log("FAULT: whole host crash (kill postgres + vietful + cdms), down 15s")
    # the emulating clients are "other machines": they keep running and retrying
    sh("docker", "compose", "kill", "postgres", "vietful", "cdms", capture=True)
    time.sleep(15)
    sh("docker", "compose", "up", "-d", capture=True)
    return ["all service containers SIGKILL, down 15s, `compose up -d`"]


SCENARIOS = {  # name: (description, fault, start a slow poll so the fault hits it mid-scan)
    "kill-cdms": ("CDMS process crashes twice during load", fault_kill_cdms, True),
    "kill-postgres": ("Database crashes and is down for 25 s", fault_kill_postgres, True),
    "vietful-failures": ("Vietful returns errors/latency, then crashes", fault_vietful, False),
    "revoke-tokens": ("Vietful invalidates all OAuth tokens", fault_revoke_tokens, True),
    "host-crash": ("Whole machine crash: every container killed", fault_host_crash, True),
}
# Excel big enough (~30 s of processing) to still be running when the fault hits
LOAD = {"cb_rate": 40, "cb_duration": 90, "excel_rows": 40000}


def run_scenario(name: str) -> dict:
    desc, fault, slow_poll = SCENARIOS[name]
    run_dir = RUNS / name
    log(f"===== {name}: {desc}")
    t0 = time.time()
    reset(run_dir)
    monitor = Monitor(run_dir / "monitor.jsonl")
    monitor.start()
    start_load(run_dir, LOAD, slow_poll)
    at_fault = snapshot_now()
    notes = fault()
    if slow_poll:
        end_slow_poll()
    final_polls = settle(run_dir)
    ev = evidence(monitor.stop(), at_fault)
    checks = verify(run_dir)
    ok = all(c["ok"] for c in checks.values())
    _, status = http("GET", f"{CDMS}/admin/status")
    result = {"scenario": name, "description": desc, "ok": ok, "faults": notes, "in_flight_at_fault": ev,
              "checks": checks, "final_polls": final_polls, "cdms_status": status,
              "duration_s": round(time.time() - t0)}
    (run_dir / "result.json").write_text(json.dumps(result, indent=2, default=str))
    log(f"===== {name}: {'PASS' if ok else 'FAIL'} " + ", ".join(f"{k}={'ok' if c['ok'] else 'FAIL'}"
                                                                for k, c in checks.items())
        + f" | in flight: {ev}")
    return result


def write_report(results: list[dict]) -> Path:
    lines = ["# Failure test report", "", f"Generated {time.strftime('%Y-%m-%d %H:%M:%S')}", "",
             "| Scenario | Faults | In flight when fault hit | Invariants | = Vietful | = Callback client | Excel | Result |",
             "|---|---|---|---|---|---|---|---|"]
    mark = lambda c: "✅" if c["ok"] else "❌"  # noqa: E731
    for r in results:
        c = r["checks"]
        cb = c["callback_client_matches"]
        ev = r.get("in_flight_at_fault") or {}
        fl = []
        if ev.get("poll"):
            p = ev["poll"]
            fl.append(f"poll run at page {p['last_page_at_fault']} → "
                      f"{'completed after fault' if p['completed_after_fault'] else 'NOT completed'}")
        if ev.get("excel"):
            x = ev["excel"]
            fl.append(f"Excel job at row {x['last_row_at_fault']}/{x['total_rows']} → "
                      f"{'completed after fault' if x['completed_after_fault'] else 'NOT completed'}")
        lines.append(
            f"| {r['scenario']} | {'; '.join(r['faults'])} | {'<br>'.join(fl) or '⚠️ nothing in flight'} | "
            f"{mark(c['invariants'])} | "
            f"{mark(c['vietful_matches'])} {c['vietful_matches'].get('products', '')} | "
            f"{mark(cb)} {cb.get('products', '')} products, {cb.get('acked_events', '')} events, "
            f"{cb.get('retries', 0)} retries | {mark(c['excel_matches'])} | {'PASS' if r['ok'] else 'FAIL'} |")
    path = RUNS / "report.md"
    path.write_text("\n".join(lines) + "\n")
    return path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenarios", nargs="*", help=f"default: all ({', '.join(SCENARIOS)})")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if args.list:
        for k, (d, _, _) in SCENARIOS.items():
            print(f"{k:18} {d}")
        return 0
    names = args.scenarios or list(SCENARIOS)
    unknown = [n for n in names if n not in SCENARIOS]
    if unknown:
        ap.error(f"unknown scenario(s): {unknown}")
    RUNS.mkdir(exist_ok=True)
    results = []
    try:
        for n in names:
            try:
                results.append(run_scenario(n))
            except Exception as e:  # noqa: BLE001
                log(f"===== {n}: ERROR {type(e).__name__}: {e}")
                results.append({"scenario": n, "ok": False, "faults": [f"harness error: {e}"],
                                "checks": {k: {"ok": False} for k in
                                           ("invariants", "vietful_matches", "callback_client_matches", "excel_matches")}})
    finally:
        rm_containers()
    report = write_report(results)
    print(report.read_text())
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
