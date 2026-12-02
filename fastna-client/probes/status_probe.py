"""Probe how FAST-NA Cloud reports a request's status while it is processing.

Submits one FASTA file, then polls GET /api/{request_id} for ONLY that request, at least
MIN_GAP seconds apart (the documented limit is one call per 5 seconds). Every call is
appended to a JSONL log so the real status values and error bodies can be read afterwards.
Finally deletes its own request, then reads it once more to see what a deleted id returns.

Credentials come from FASTNA_USER_ID and FASTNA_API_KEY (never hardcoded).
Usage: python3 probes/status_probe.py testdata/harmless_valid.fasta runs/2026-12-02/status_probe.jsonl
"""

import json
import os
import sys
import time
import uuid

import httpx

from fastna_client import read_fasta

BASE = "https://fastnacloud.com/scan"
MIN_GAP = 5.0
MAX_WAIT = 120.0

HEADERS = {"x-account-id": os.environ["FASTNA_USER_ID"], "x-api-key": os.environ["FASTNA_API_KEY"]}
_last_call = 0.0


def call(log, label, method, path, **kwargs):
    """One logged API call, never closer than MIN_GAP seconds to the previous one."""
    global _last_call
    wait = MIN_GAP - (time.monotonic() - _last_call)
    if wait > 0:
        time.sleep(wait)
    t0 = time.monotonic()
    response = httpx.request(method, BASE + path, headers=HEADERS, timeout=30, **kwargs)
    _last_call = time.monotonic()
    try:
        body = response.json()
    except ValueError:
        body = response.text[:300]
    entry = {
        "label": label,
        "t": round(t0, 2),
        "method": method,
        "path": path,
        "http": response.status_code,
        "body": body,
    }
    log.write(json.dumps(entry) + "\n")
    log.flush()
    print(f"{label:<22} {method:<6} {path:<48} -> {response.status_code} {json.dumps(body)[:160]}")
    return response


def main(fasta, log_path):
    data = [s.to_payload() for s in read_fasta(fasta)]
    os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
    with open(log_path, "a", encoding="utf8") as log:
        call(log, "unknown-id (control)", "GET", f"/api/{uuid.uuid4()}")
        submit = call(log, "submit", "POST", "/api/", json=data)
        submit.raise_for_status()
        request_id = submit.json()["request_id"]
        start = time.monotonic()
        seen = []
        while time.monotonic() - start < MAX_WAIT:
            poll = call(log, f"poll {len(seen) + 1}", "GET", f"/api/{request_id}")
            body = (
                poll.json()
                if poll.headers.get("content-type", "").startswith("application/json")
                else {}
            )
            status = body.get("status") if isinstance(body, dict) else None
            seen.append((poll.status_code, status))
            if status == "complete":
                break
        call(log, "delete (own id)", "DELETE", f"/api/{request_id}")
        call(log, "get after delete", "GET", f"/api/{request_id}")
    print("\nstatuses seen while polling:", seen)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
