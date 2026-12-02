"""Look for transient 404s (and in-progress statuses) by polling a NEW request immediately and often.

Context: Evan reports that the service answers 404 for requests that are still processing. Our first
probe waited 5 s before its first check and saw only "complete". Here we poll every POLL_GAP seconds
from the moment of submission, deliberately faster than the documented one-call-per-5-seconds guideline,
for a few seconds per request. Earlier runs made several calls per second without a 429.

Cost: one sequence per iteration (a 300-base slice of the seeded random test sequence). Also logs the
X-Service-Usage header from each submit, to see whether it changed shape like /api/usage did.

Usage: python3 probes/early_poll_probe.py testdata/harmless_valid.fasta LOG.jsonl [iterations]
"""

import json
import os
import sys
import time

import httpx

from fastna_client import read_fasta

BASE = "https://fastnacloud.com/scan"
POLL_GAP = 0.5
MAX_WAIT = 30.0
HEADERS = {"x-account-id": os.environ["FASTNA_USER_ID"], "x-api-key": os.environ["FASTNA_API_KEY"]}


def call(log, label, method, path, **kwargs):
    t0 = time.monotonic()
    response = httpx.request(method, BASE + path, headers=HEADERS, timeout=30, **kwargs)
    try:
        body = response.json()
    except ValueError:
        body = response.text[:200]
    entry = {
        "label": label,
        "method": method,
        "path": path,
        "http": response.status_code,
        "body": body,
        "usage_header": response.headers.get("x-service-usage"),
        "retry_after": response.headers.get("retry-after"),
    }
    log.write(json.dumps(entry) + "\n")
    log.flush()
    return response, t0


def main(fasta, log_path, iterations):
    record = read_fasta(fasta)[-1]
    summary = []
    os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
    with open(log_path, "a", encoding="utf8") as log:
        for i in range(1, iterations + 1):
            payload = [{"id": f"early_probe_{i}", "sequence": record.sequence[:300]}]
            submit, t_submit = call(log, f"iter{i} submit", "POST", "/api/", json=payload)
            print(f"iter {i}: submit -> {submit.status_code} {json.dumps(submit.json())[:100]}")
            print(f"        usage header: {submit.headers.get('x-service-usage')}")
            request_id = submit.json()["request_id"]
            seen = []
            while time.monotonic() - t_submit < MAX_WAIT:
                poll, _ = call(log, f"iter{i} poll", "GET", f"/api/{request_id}")
                status = poll.json().get("status") if poll.status_code == 200 else None
                seen.append((round(time.monotonic() - t_submit, 1), poll.status_code, status))
                if status == "complete" or poll.status_code == 429:
                    break
                time.sleep(POLL_GAP)
            call(log, f"iter{i} delete", "DELETE", f"/api/{request_id}")
            print(f"        polls (seconds since submit, http, status): {seen}")
            summary.append(seen)
            time.sleep(5.0)  # keep iterations apart
    print(
        "\ndistinct (http, status) pairs seen:",
        sorted({(h, s) for run in summary for _, h, s in run}, key=str),
    )


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 3)
