"""Exceptions raised by the FAST-NA client.

The hierarchy is organised by what a caller should *do*, not by HTTP code:

* ``InvalidInputError``  - fix the input; retrying the same request cannot help.
* ``AuthError``          - fix credentials or the account; retrying cannot help.
* ``RateLimitedError`` / ``ServerError`` - transient; the client already retried before raising.
* ``SubmissionStateUnknown`` - a POST failed in a way where the server may or may not have accepted it.
* ``ScanTimeoutError``   - the request was accepted but no result arrived in time.
"""

from __future__ import annotations


class FastNAError(Exception):
    """Base class for every error raised by this package."""

    def __init__(self, message: str, *, status_code: int | None = None, detail: object = None):
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class ConfigError(FastNAError):
    """The client is missing configuration (for example credentials)."""


class AuthError(FastNAError):
    """HTTP 400, 401 or 403: missing headers, bad credentials, or an inactive plan."""


class InvalidInputError(FastNAError):
    """HTTP 422: the server rejected the submitted sequences. ``detail`` holds its explanation."""


class NotFoundError(FastNAError):
    """HTTP 404 for a request id the server does not know (never submitted, or already deleted)."""


class RateLimitedError(FastNAError):
    """HTTP 429 that persisted after retries. May mean call frequency, quota, or too many pending requests."""

    def __init__(self, message: str, *, retry_after: float | None = None, **kwargs):
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class ServerError(FastNAError):
    """HTTP 5xx that persisted after retries."""


class SubmissionStateUnknown(ServerError):
    """A submit failed after the request may have reached the server.

    The scan may exist (and may have used quota). The client does not retry such a POST on its own,
    because a blind retry could submit the same sequences twice.
    """


class ScanTimeoutError(FastNAError):
    """The scan was accepted but did not complete in time. ``request_id`` identifies it."""

    def __init__(self, message: str, *, request_id: str, **kwargs):
        super().__init__(message, **kwargs)
        self.request_id = request_id


class ProtocolError(FastNAError):
    """The server replied, but not in a shape this client can use."""
