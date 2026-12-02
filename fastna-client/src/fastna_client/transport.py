"""HTTP transport: rate limiting, retries and mapping of replies to typed errors.

Retry rules (the important design decision):

* ``GET`` / ``DELETE`` are idempotent, so they are retried on 429 and 5xx and on network errors.
* ``POST`` (submit) is **not** idempotent: a retry after an ambiguous failure could submit the same
  sequences twice and spend weekly quota twice. A POST is retried only when the server clearly did
  not take it: HTTP 429, HTTP 503 ("no backend available"), or a connection that never opened.
  Any other POST failure raises ``SubmissionStateUnknown`` and leaves the decision to the caller.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from . import errors

log = logging.getLogger("fastna_client")

IDEMPOTENT_METHODS = frozenset({"GET", "DELETE", "HEAD"})


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 6  # total tries, including the first
    base_delay: float = 2.0
    max_delay: float = 60.0
    jitter: float = 0.1  # fraction of the delay added at random, so parallel clients do not sync up
    idempotent_statuses: frozenset[int] = frozenset({429, 500, 502, 503, 504})
    post_statuses: frozenset[int] = frozenset({429, 503})


class RateLimiter:
    """Keeps at least ``min_interval`` seconds between the starts of consecutive calls."""

    def __init__(
        self, min_interval: float, clock: Callable[[], float], sleep: Callable[[float], None]
    ):
        self.min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            if self._last is not None:
                remaining = self._last + self.min_interval - self._clock()
                if remaining > 0:
                    self._sleep(remaining)
            self._last = self._clock()


def _detail(response: httpx.Response) -> Any:
    try:
        body = response.json()
    except ValueError:
        return response.text[:300]
    if isinstance(body, Mapping) and "detail" in body:
        return body["detail"]
    return body


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    try:
        return max(float(value), 0.0) if value is not None else None
    except ValueError:
        return None  # an HTTP-date; ignore and use our own backoff


def error_for(response: httpx.Response, method: str) -> errors.FastNAError:
    """Build the typed error for a non-2xx reply. Never includes request headers (credentials)."""
    code = response.status_code
    detail = _detail(response)
    message = f"{method} {response.request.url.path} -> HTTP {code}: {detail}"
    kwargs = {"status_code": code, "detail": detail}
    if code in (400, 401, 403):
        return errors.AuthError(message, **kwargs)
    if code == 404:
        return errors.NotFoundError(message, **kwargs)
    if code == 422:
        return errors.InvalidInputError(message, **kwargs)
    if code == 429:
        return errors.RateLimitedError(message, retry_after=_retry_after(response), **kwargs)
    if code >= 500:
        if method == "POST" and code != 503:
            return errors.SubmissionStateUnknown(message, **kwargs)
        return errors.ServerError(message, **kwargs)
    return errors.FastNAError(message, **kwargs)


class Transport:
    def __init__(
        self,
        http: httpx.Client,
        base_url: str,
        headers: Mapping[str, str],
        limiter: RateLimiter,
        retry: RetryPolicy,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ):
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._headers = dict(headers)
        self._limiter = limiter
        self._retry = retry
        self._sleep = sleep
        self._rng = rng or random.Random()

    def _pause(self, delay: float, hint: float | None) -> float:
        wait = hint if hint is not None else delay
        wait = min(wait, self._retry.max_delay) * (1 + self._retry.jitter * self._rng.random())
        self._sleep(wait)
        return min(delay * 2, self._retry.max_delay)

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Send one logical call; return the 2xx response or raise a typed error."""
        policy = self._retry
        retry_statuses = policy.post_statuses if method == "POST" else policy.idempotent_statuses
        url = self._base_url + path
        delay = policy.base_delay
        for attempt in range(1, policy.max_attempts + 1):
            last_try = attempt == policy.max_attempts
            self._limiter.wait()
            try:
                response = self._http.request(method, url, headers=self._headers, **kwargs)
            except httpx.TransportError as exc:
                never_sent = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
                if method not in IDEMPOTENT_METHODS and not never_sent:
                    raise errors.SubmissionStateUnknown(
                        f"{method} {path} failed after it may have been sent: {type(exc).__name__}"
                    ) from exc
                if last_try:
                    raise errors.ServerError(
                        f"{method} {path} failed: {type(exc).__name__}"
                    ) from exc
                log.warning(
                    "%s %s: %s; retrying (attempt %d)", method, path, type(exc).__name__, attempt
                )
                delay = self._pause(delay, None)
                continue
            if response.is_success:
                return response
            if response.status_code in retry_statuses and not last_try:
                log.warning(
                    "%s %s -> HTTP %d; retrying (attempt %d)",
                    method,
                    path,
                    response.status_code,
                    attempt,
                )
                delay = self._pause(delay, _retry_after(response))
                continue
            raise error_for(response, method)
        raise AssertionError("unreachable")  # pragma: no cover
