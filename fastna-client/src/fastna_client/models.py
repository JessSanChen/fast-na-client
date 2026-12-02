"""Typed views of FAST-NA replies.

Design rules:

* Parsing is **tolerant**. The service changed its usage report from lists to dicts without notice, and
  the example client crashed. Here an unrecognised shape yields an empty/partial view with ``raw`` kept,
  never an exception.
* ``raw`` is always retained so nothing the server said is lost (audit trail, new fields).
* A sequence the server could not screen (``status == "error"``) is **not** a clean result. Use
  ``SequenceVerdict.screened`` / ``ScanResult.all_screened`` before treating anything as clear.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

MATCH = "match"
NO_MATCH = "no match"
ERROR = "error"

# Statuses of a *request* (top level). Documented: uploaded, complete, incomplete, not found.
# Only "uploaded" and "complete" have been observed so far (see docs/FINDINGS.md).
COMPLETE_STATUSES = frozenset({"complete", "completed"})


@dataclass(frozen=True)
class QuerySequence:
    """One sequence to screen. ``id`` comes back in the results as ``query_id``."""

    id: str
    sequence: str

    def to_payload(self) -> dict[str, str]:
        return {"id": self.id, "sequence": self.sequence}


@dataclass(frozen=True)
class UsageLimit:
    category: str  # "bases", "sequences" or "scans"
    period: str  # for example "weekly" or "per-request"
    limit: int | None
    used: int | None = None
    reset_at: str | None = None

    @property
    def remaining(self) -> int | None:
        if self.limit is None or self.used is None:
            return None
        return max(self.limit - self.used, 0)


@dataclass(frozen=True)
class UsageReport:
    plan: str | None
    limits: tuple[UsageLimit, ...]
    raw: Any = field(repr=False, compare=False, default=None)

    def find(self, category: str, period: str | None = None) -> UsageLimit | None:
        for item in self.limits:
            if item.category == category and (period is None or item.period == period):
                return item
        return None


def _as_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _limit_from(category: str, period: str, metric: Mapping[str, Any]) -> UsageLimit:
    return UsageLimit(
        category=category,
        period=period,
        limit=_as_int(metric.get("limit")),
        used=_as_int(metric.get("used")),
        reset_at=metric.get("reset_at") if isinstance(metric.get("reset_at"), str) else None,
    )


def parse_usage(payload: Any) -> UsageReport:
    """Parse a usage report, accepting both shapes seen so far.

    * list shape (until at least 2026-11-28; inferred from the example client):
      ``{"sequences": [{"period": "weekly", "limit": 50, "used": 2, "reset_at": "..."}]}``
    * dict shape (observed 2026-12-02): ``{"sequences": {"weekly": {"limit": 50, "used": 2, ...}}}``

    Anything else yields a report with no limits and the original payload in ``raw``.
    """
    if not isinstance(payload, Mapping):
        return UsageReport(plan=None, limits=(), raw=payload)
    limits: list[UsageLimit] = []
    for category in ("bases", "sequences", "scans"):
        section = payload.get(category)
        if isinstance(section, Mapping):
            for period, metric in section.items():
                if isinstance(metric, Mapping):
                    limits.append(_limit_from(category, str(period), metric))
        elif isinstance(section, list):
            for metric in section:
                if isinstance(metric, Mapping):
                    limits.append(_limit_from(category, str(metric.get("period", "")), metric))
    plan = payload.get("plan")
    return UsageReport(
        plan=plan if isinstance(plan, str) else None, limits=tuple(limits), raw=payload
    )


def parse_usage_header(value: str | None) -> UsageReport | None:
    """Parse the ``X-Service-Usage`` header. Returns None if absent or unreadable; never raises."""
    if not value:
        return None
    try:
        return parse_usage(json.loads(value))
    except (ValueError, TypeError):
        return None


@dataclass(frozen=True)
class RegionMatch:
    """A matched region of a query. Positions are 1-based, inclusive, in forward DNA coordinates."""

    cluster_id: str | None
    cluster_description: str | None
    query_start: int | None
    query_end: int | None
    raw: Any = field(repr=False, compare=False, default=None)


@dataclass(frozen=True)
class SequenceVerdict:
    query_id: str
    status: str  # "match", "no match" or "error" (unknown values are kept as-is)
    error_message: str
    regions: tuple[RegionMatch, ...]
    raw: Any = field(repr=False, compare=False, default=None)

    @property
    def flagged(self) -> bool:
        return self.status == MATCH

    @property
    def screened(self) -> bool:
        """True only if the server reached a real verdict (match / no match)."""
        return self.status in (MATCH, NO_MATCH)


@dataclass(frozen=True)
class ScanResult:
    request_id: str
    status: str  # top-level request status, normally "complete"
    results_status: str | None  # results.status: "completed" or "error"
    rule_set_version: str | None
    software_version: str | None
    error_message: str
    verdicts: tuple[SequenceVerdict, ...]
    raw: Any = field(repr=False, compare=False, default=None)

    @property
    def flagged(self) -> bool:
        return any(v.flagged for v in self.verdicts)

    @property
    def all_screened(self) -> bool:
        """True only if the run completed and every sequence got a real verdict."""
        return self.results_status == "completed" and all(v.screened for v in self.verdicts)

    def verdict_for(self, query_id: str) -> SequenceVerdict | None:
        return next((v for v in self.verdicts if v.query_id == query_id), None)


def _region_from(item: Mapping[str, Any]) -> RegionMatch:
    cluster = item.get("match_cluster") if isinstance(item.get("match_cluster"), Mapping) else {}
    return RegionMatch(
        cluster_id=cluster.get("cluster_id"),
        cluster_description=cluster.get("cluster_description"),
        query_start=_as_int(item.get("query_start")),
        query_end=_as_int(item.get("query_end")),
        raw=item,
    )


def _verdict_from(item: Mapping[str, Any]) -> SequenceVerdict:
    regions = item.get("cluster_match_regions")
    return SequenceVerdict(
        query_id=str(item.get("query_id", "")),
        status=str(item.get("status", "")),
        error_message=str(item.get("error_message") or ""),
        regions=tuple(_region_from(r) for r in regions if isinstance(r, Mapping))
        if isinstance(regions, list)
        else (),
        raw=item,
    )


def parse_scan_result(payload: Mapping[str, Any]) -> ScanResult:
    """Parse a ``GET /api/{request_id}`` reply that carries results."""
    results = payload.get("results")
    results = results if isinstance(results, Mapping) else {}
    summaries: Iterable[Any] = results.get("query_summaries") or []
    return ScanResult(
        request_id=str(payload.get("request_id", "")),
        status=str(payload.get("status", "")),
        results_status=results.get("status") if isinstance(results.get("status"), str) else None,
        rule_set_version=results.get("rule_set_version"),
        software_version=results.get("software_version"),
        error_message=str(results.get("error_message") or ""),
        verdicts=tuple(_verdict_from(s) for s in summaries if isinstance(s, Mapping)),
        raw=payload,
    )


@dataclass(frozen=True)
class Submission:
    request_id: str
    status: str
    usage: UsageReport | None  # from the X-Service-Usage header, if present and readable
    raw: Any = field(repr=False, compare=False, default=None)


@dataclass(frozen=True)
class RequestState:
    """What ``GET /api/{request_id}`` said. ``result`` is set once results are present."""

    request_id: str
    status: str
    result: ScanResult | None
    raw: Any = field(repr=False, compare=False, default=None)

    @property
    def done(self) -> bool:
        return self.result is not None


def parse_request_state(payload: Mapping[str, Any]) -> RequestState:
    """Treat a request as done when it carries results, or says it is complete."""
    status = str(payload.get("status", ""))
    has_results = isinstance(payload.get("results"), Mapping)
    done = has_results or status in COMPLETE_STATUSES
    return RequestState(
        request_id=str(payload.get("request_id", "")),
        status=status,
        result=parse_scan_result(payload) if done and has_results else None,
        raw=payload,
    )
