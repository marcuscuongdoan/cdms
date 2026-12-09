"""REST-based client: upload .xlsx files to CDMS and wait for the jobs to finish.

    python excel_upload_client.py products.xlsx [more.xlsx ...] [--url http://localhost:8000]

Retries the upload on network errors / 5xx (safe: CDMS dedupes by file content), then
polls GET /uploads/{job_id} until completed/failed and prints the job results as JSON.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx


def upload(client: httpx.Client, url: str, path: Path, max_retries: int = 8) -> dict:
    for attempt in range(max_retries + 1):
        try:
            with path.open("rb") as f:
                r = client.post(f"{url}/uploads", files={"file": (path.name, f)})
            if r.status_code in (200, 202):
                return r.json()
            if r.status_code < 500:
                return {"error": f"HTTP {r.status_code}", "detail": r.text[:300]}
        except httpx.TransportError as e:
            print(f"upload {path.name}: {type(e).__name__}, retrying", file=sys.stderr)
        time.sleep(min(10.0, 0.5 * 2 ** attempt))
    return {"error": "gave up"}


def wait(client: httpx.Client, url: str, job_id: str, timeout: float) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            j = client.get(f"{url}/uploads/{job_id}").json()
            if j.get("status") in ("completed", "failed"):
                return j
        except (httpx.TransportError, ValueError):
            pass  # CDMS restarting: keep waiting, the job resumes on its own
        time.sleep(0.5)
    return {"job_id": job_id, "status": "timeout"}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--url", default=os.getenv("CDMS_URL", "http://localhost:8000"))
    ap.add_argument("--no-wait", action="store_true")
    ap.add_argument("--timeout", type=float, default=600)
    args = ap.parse_args()
    url = args.url.rstrip("/")
    results = []
    with httpx.Client(timeout=60) as client:
        for path in args.files:
            res = upload(client, url, path)
            if "job_id" in res and not args.no_wait:
                res = {**wait(client, url, res["job_id"], args.timeout), "duplicate": res.get("duplicate")}
            results.append({"file": str(path), **res})
    print(json.dumps(results, indent=2, default=str))


if __name__ == "__main__":
    main()
