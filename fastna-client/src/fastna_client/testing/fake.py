"""In-memory fake of the FAST-NA Cloud API for tests (no network, virtual time).

Shipped inside the package (``fastna_client.testing``) so code built on the client, such as a gateway, can
test against the same fake.

Reply shapes follow what we OBSERVED against the real service (see docs/FINDINGS.md and
docs/api-snapshots/). Behaviour we have not observed is marked ASSUMED and exists only so the client can
be tested against the failure modes Evan reported. A contract test checks results against the official
OpenAPI schema so this fake cannot silently drift from it.

"Flagged" results are synthetic: a made-up cluster, never real organism data.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

# ASSUMED: the real set of accepted letters is not documented. The real 422 body shape IS observed.
VALID_LETTERS = set("ACGTUNRYKMSWBDHV")
PREFIX = "/scan"


class FakeClock:
    """Virtual time: ``sleep`` advances ``now``, so tests never really wait."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


@dataclass
class Faults:
    processing_seconds: float = 2.0
    transient_404_seconds: float = (
        0.0  # GET answers 404 this long after submit (Evan's report; ASSUMED)
    )
    stuck: bool = False  # never completes (Evan's report; ASSUMED)
    usage_shape: str = "dict"  # "dict" observed 2026-12-02; "list" inferred older shape
    usage_header: str | None = "auto"  # "auto", "garbage" or None (omit header)
    flag_ids: set[str] = field(default_factory=set)  # sequence ids reported as "match"
    error_ids: set[str] = field(default_factory=set)  # sequence ids reported as "error"
    # (method, status, headers) consumed first-in-first-out by the next call with that method
    queued: list[tuple[str, int, dict[str, str]]] = field(default_factory=list)


class FakeFastNA:
    def __init__(self, account_id: str = "acct-test", api_key: str = "key-test") -> None:
        self.account_id = account_id
        self.api_key = api_key
        self.clock = FakeClock()
        self.faults = Faults()
        self.weekly_limit = 50
        self.weekly_used = 0
        self.max_bases_per_request = 2000
        self.requests: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str, float]] = []  # (method, path, virtual time)
        self.submitted: list[
            list[dict[str, str]]
        ] = []  # every accepted request body, kept after delete
        self._counter = 0

    def new_client(self, **overrides):
        """A FastNAClient wired to this fake and its virtual clock."""
        from fastna_client.client import FastNAClient
        from fastna_client.transport import RetryPolicy

        options = {
            "account_id": self.account_id,
            "api_key": self.api_key,
            "base_url": "https://fake.invalid/scan",
            "min_interval": 5.0,
            "retry": RetryPolicy(jitter=0.0),
            "http_client": httpx.Client(transport=self.transport()),
            "clock": self.clock.now,
            "sleep": self.clock.sleep,
        }
        options.update(overrides)
        return FastNAClient(**options)

    # -- helpers -------------------------------------------------------------------------------
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def paths_called(self, method: str | None = None) -> list[str]:
        return [p for m, p, _ in self.calls if method is None or m == method]

    def usage_payload(self) -> dict[str, Any]:
        reset = "2026-12-06T00:00:00+00:00"
        if self.faults.usage_shape == "list":
            return {
                "plan": "Basic",
                "bases": [{"limit": self.max_bases_per_request, "period": "per-request"}],
                "sequences": [
                    {
                        "limit": self.weekly_limit,
                        "used": self.weekly_used,
                        "period": "weekly",
                        "reset_at": reset,
                    }
                ],
                "scans": [],
            }
        return {
            "plan": "Basic",
            "scans": {},
            "sequences": {
                "weekly": {"limit": self.weekly_limit, "used": self.weekly_used, "reset_at": reset}
            },
            "bases": {"per-request": {"limit": self.max_bases_per_request}},
        }

    def _json(
        self, status: int, body: Any, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        return httpx.Response(status, json=body, headers=headers or {})

    def _result_payload(self, request_id: str, records: list[dict[str, str]]) -> dict[str, Any]:
        summaries = []
        for record in records:
            status, regions, message = "no match", [], ""
            if record["id"] in self.faults.error_ids:
                status, message = "error", "synthetic per-sequence error"
            elif record["id"] in self.faults.flag_ids:
                status = "match"
                piece = record["sequence"][:30]
                regions = [
                    {
                        "match_cluster": {
                            "cluster_id": "FAKE_CLUSTER_1",
                            "cluster_description": "Synthetic test cluster (not a real organism)",
                            "taxonomies": [{"name": "Fake taxon", "txid": 1}],
                        },
                        "query_start": 1,
                        "query_end": len(piece),
                        "query_sequence": piece,
                        "match_regions": [
                            {
                                "match_id": "FAKE.1",
                                "match_description": "synthetic test match",
                                "match_alphabet": "DNA",
                                "match_direction": "FORWARD",
                                "match_start": 1,
                                "match_end": len(piece),
                                "match_sequence": piece,
                                "match_type": "kmer",
                                "query_start": 1,
                                "query_end": len(piece),
                            }
                        ],
                    }
                ]
            summaries.append(
                {
                    "cluster_match_regions": regions,
                    "error_message": message,
                    "query_id": record["id"],
                    "status": status,
                }
            )
        return {
            "request_id": request_id,
            "status": "complete",
            "results": {
                "error_message": "",
                "query_summaries": summaries,
                "rule_set_version": "fake-manifest",
                "software_version": "0.0-fake",
                "status": "completed",
            },
        }

    # -- the server ----------------------------------------------------------------------------
    def handler(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        self.calls.append((method, path, self.clock.now()))
        for i, (queued_method, status, headers) in enumerate(self.faults.queued):
            if queued_method == method:
                del self.faults.queued[i]
                return self._json(status, {"detail": "injected fault"}, headers)
        account, key = request.headers.get("x-account-id"), request.headers.get("x-api-key")
        if not account or not key:
            return self._json(400, {"detail": "Missing required headers"})
        if (account, key) != (self.account_id, self.api_key):
            return self._json(401, {"detail": "Invalid Account ID / API key pair"})
        if not path.startswith(PREFIX):
            return httpx.Response(301, headers={"location": "https://example.invalid" + path})
        route = path[len(PREFIX) :]
        if method == "GET" and route == "/health":
            return self._json(
                200,
                {
                    "timestamp": "2026-12-02T00:00:00+00:00",
                    "status": "running",
                    "database": "connected",
                },
            )
        if method == "GET" and route == "/api/usage":
            return self._json(200, self.usage_payload())
        if method == "POST" and route == "/api/":
            return self._submit(request)
        if (
            method == "GET" and route == "/api/"
        ):  # account-wide list; the client must never call this
            ready = [rid for rid, r in self.requests.items() if self._is_done(r)]
            return self._json(200, ready)
        if route.startswith("/api/") and method in ("GET", "DELETE"):
            return self._one(method, route[len("/api/") :])
        return self._json(404, {"detail": "Not Found"})

    def _submit(self, request: httpx.Request) -> httpx.Response:
        records = json.loads(request.content)
        bad = {}
        for record in records:
            letters = set(record["sequence"].upper()) - VALID_LETTERS
            if letters:
                bad[record["id"]] = [f"Invalid DNA nucleotide codes: {', '.join(sorted(letters))}"]
        if bad:  # observed body shape; rejected requests do not use quota (observed)
            return self._json(422, {"detail": bad})
        if (
            self.weekly_used + len(records) > self.weekly_limit
        ):  # ASSUMED status code for "quota exhausted"
            return self._json(429, {"detail": "weekly sequence limit reached"})
        self._counter += 1
        request_id = str(uuid.UUID(int=self._counter))
        self.weekly_used += len(records)
        self.submitted.append(records)
        self.requests[request_id] = {"records": records, "submitted": self.clock.now()}
        headers = {}
        if self.faults.usage_header == "auto":
            headers["X-Service-Usage"] = json.dumps(self.usage_payload())
        elif self.faults.usage_header == "garbage":
            headers["X-Service-Usage"] = "not json {"
        return self._json(201, {"request_id": request_id, "status": "uploaded"}, headers)

    def _is_done(self, entry: dict[str, Any]) -> bool:
        if self.faults.stuck:
            return False
        return self.clock.now() - entry["submitted"] >= self.faults.processing_seconds

    def _one(self, method: str, request_id: str) -> httpx.Response:
        entry = self.requests.get(request_id)
        missing = self._json(404, {"detail": f"Request could not be found: {request_id}"})
        if entry is None:
            return missing
        if method == "DELETE":
            del self.requests[request_id]
            return httpx.Response(204)
        if self.clock.now() - entry["submitted"] < self.faults.transient_404_seconds:
            return missing
        if self._is_done(entry):
            return self._json(200, self._result_payload(request_id, entry["records"]))
        # Observed 2026-12-02: in-progress is HTTP 202 with this status text (not in the documented enum).
        return self._json(202, {"request_id": request_id, "status": "still processing file"})
