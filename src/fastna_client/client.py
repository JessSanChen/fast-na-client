"""High-level FAST-NA Cloud client."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from . import errors
from .models import (
    COMPLETE_STATUSES,
    QuerySequence,
    RequestState,
    ScanResult,
    Submission,
    UsageReport,
    parse_request_state,
    parse_usage,
    parse_usage_header,
)
from .transport import RateLimiter, RetryPolicy, Transport

log = logging.getLogger("fastna_client")

DEFAULT_BASE_URL = "https://fastnacloud.com/scan"
# "still processing file" arrives with HTTP 202 and is NOT in the documented status list (observed 2026-12-02).
KNOWN_IN_PROGRESS = frozenset({"uploaded", "incomplete", "still processing file"})
_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _check_id(request_id: str) -> str:
    if not _ID_PATTERN.match(request_id):
        raise ValueError(f"unexpected request id {request_id!r}")
    return request_id


class FastNAClient:
    """Talks to FAST-NA Cloud on behalf of ONE caller.

    * Only ever reads or deletes request ids this client submitted. It deliberately has no method for
      the account-wide ``GET /api/`` list: on a shared account that list contains other callers' results.
    * Honours the documented limit of one call per ``min_interval`` seconds (default 5).
    * Credentials default to ``FASTNA_USER_ID`` and ``FASTNA_API_KEY`` (same names as the example client).
    """

    def __init__(
        self,
        account_id: str | None = None,
        api_key: str | None = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        min_interval: float = 5.0,
        timeout: float = 30.0,
        retry: RetryPolicy | None = None,
        http_client: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        account_id = account_id or os.environ.get("FASTNA_USER_ID")
        api_key = api_key or os.environ.get("FASTNA_API_KEY")
        if not account_id or not api_key:
            raise errors.ConfigError(
                "set FASTNA_USER_ID and FASTNA_API_KEY (or pass account_id and api_key)"
            )
        self.account_id = account_id
        self.base_url = base_url
        self._clock = clock
        self._sleep = sleep
        self._http = http_client or httpx.Client(timeout=timeout)
        self._transport = Transport(
            self._http,
            base_url,
            {"x-account-id": account_id, "x-api-key": api_key},
            RateLimiter(min_interval, clock, sleep),
            retry or RetryPolicy(),
            sleep,
        )
        self.last_usage: UsageReport | None = None

    def __repr__(self) -> str:  # never show the API key
        return f"FastNAClient(account_id={self.account_id!r}, base_url={self.base_url!r})"

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> FastNAClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- single calls -------------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        return self._transport.request("GET", "/health").json()

    def usage(self) -> UsageReport:
        report = parse_usage(self._transport.request("GET", "/api/usage").json())
        self.last_usage = report
        return report

    def submit(self, sequences: Sequence[QuerySequence]) -> Submission:
        """Submit sequences as one request. Fails locally, without a call, on obviously bad input."""
        if not sequences:
            raise ValueError("no sequences to submit")
        ids = [s.id for s in sequences]
        if len(set(ids)) != len(ids):
            raise ValueError("sequence ids must be unique within a request")
        if any(not s.sequence for s in sequences):
            raise ValueError("empty sequence in request")
        response = self._transport.request(
            "POST", "/api/", json=[s.to_payload() for s in sequences]
        )
        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("request_id"), str):
            raise errors.ProtocolError("submit reply has no request_id", detail=body)
        usage = parse_usage_header(response.headers.get("x-service-usage"))
        if usage is not None:
            self.last_usage = usage
        elif response.headers.get("x-service-usage"):
            log.warning("could not read X-Service-Usage header; continuing")
        return Submission(_check_id(body["request_id"]), str(body.get("status", "")), usage, body)

    def get(self, request_id: str) -> RequestState:
        """Check ONE request that this caller submitted."""
        body = self._transport.request("GET", f"/api/{_check_id(request_id)}").json()
        if not isinstance(body, dict):
            raise errors.ProtocolError("request reply is not an object", detail=body)
        return parse_request_state(body)

    def delete(self, request_id: str) -> bool:
        """Delete ONE request. Returns False if the server no longer has it."""
        try:
            self._transport.request("DELETE", f"/api/{_check_id(request_id)}")
        except errors.NotFoundError:
            return False
        return True

    # -- composed operations ------------------------------------------------------------------

    def wait(
        self,
        request_id: str,
        *,
        timeout: float = 300.0,
        not_found_grace: float = 60.0,
        poll_initial: float = 1.0,
        poll_max: float = 10.0,
        poll_backoff: float = 1.5,
    ) -> ScanResult:
        """Poll one request until its results arrive.

        A 404 is tolerated for ``not_found_grace`` seconds (Evan reports transient 404s while a scan is
        still processing; not yet reproduced here), then raised as ``NotFoundError``.
        """
        started = self._clock()
        first_404: float | None = None
        interval = poll_initial
        warned: set[str] = set()
        while True:
            try:
                state = self.get(request_id)
            except errors.NotFoundError:
                first_404 = self._clock() if first_404 is None else first_404
                if self._clock() - first_404 > not_found_grace:
                    raise
            else:
                first_404 = None
                if state.result is not None:
                    return state.result
                if (
                    state.status in COMPLETE_STATUSES
                ):  # the schema says results must accompany "complete"
                    raise errors.ProtocolError(
                        f"request {request_id} is {state.status!r} but carries no results",
                        detail=state.raw,
                    )
                if state.status not in KNOWN_IN_PROGRESS and state.status not in warned:
                    warned.add(state.status)
                    log.warning("unrecognised request status %r; still waiting", state.status)
            if self._clock() - started >= timeout:
                raise errors.ScanTimeoutError(
                    f"request {request_id} not complete after {timeout:.0f}s", request_id=request_id
                )
            self._sleep(interval)
            interval = min(interval * poll_backoff, poll_max)

    def scan(
        self,
        sequences: Sequence[QuerySequence],
        *,
        timeout: float = 300.0,
        delete: bool = True,
        archive_dir: str | Path | None = None,
        **wait_options: float,
    ) -> ScanResult:
        """Submit, wait, optionally archive the raw reply, then delete our own request.

        If ``archive_dir`` is set the raw reply is written there BEFORE the server copy is deleted, and
        if that write fails the server copy is kept so the result is not lost.
        """
        submission = self.submit(sequences)
        keep_on_server = False
        try:
            result = self.wait(submission.request_id, timeout=timeout, **wait_options)
            if archive_dir is not None:
                try:
                    self._archive(Path(archive_dir), result)
                except OSError:
                    keep_on_server = True
                    raise
            return result
        finally:
            if delete and not keep_on_server:
                try:
                    self.delete(submission.request_id)
                except errors.FastNAError as exc:  # never mask the original outcome
                    log.warning("could not delete request %s: %s", submission.request_id, exc)

    @staticmethod
    def _archive(directory: Path, result: ScanResult) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{_check_id(result.request_id)}.json"
        record = {"fetched_at": datetime.now(UTC).isoformat(), "response": result.raw}
        path.write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf8")
        return path
