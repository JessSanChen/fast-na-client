"""Careful client for the FAST-NA Cloud REST API."""

from .client import DEFAULT_BASE_URL, FastNAClient
from .errors import (
    AuthError,
    ConfigError,
    FastNAError,
    InvalidInputError,
    NotFoundError,
    ProtocolError,
    RateLimitedError,
    ScanTimeoutError,
    ServerError,
    SubmissionStateUnknown,
)
from .fasta import format_fasta, parse_fasta, read_fasta
from .models import (
    QuerySequence,
    RegionMatch,
    RequestState,
    ScanResult,
    SequenceVerdict,
    Submission,
    UsageLimit,
    UsageReport,
    parse_usage,
)
from .transport import RetryPolicy

__all__ = [
    "AuthError",
    "ConfigError",
    "DEFAULT_BASE_URL",
    "FastNAClient",
    "FastNAError",
    "InvalidInputError",
    "NotFoundError",
    "ProtocolError",
    "QuerySequence",
    "RateLimitedError",
    "RegionMatch",
    "RequestState",
    "RetryPolicy",
    "ScanResult",
    "ScanTimeoutError",
    "SequenceVerdict",
    "ServerError",
    "Submission",
    "SubmissionStateUnknown",
    "UsageLimit",
    "UsageReport",
    "format_fasta",
    "parse_fasta",
    "parse_usage",
    "read_fasta",
]
