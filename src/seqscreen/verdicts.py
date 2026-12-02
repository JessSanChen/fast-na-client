"""One vocabulary for what a screening tool said about one sequence.

Vendors disagree on names and granularity (FAST-NA: match / no match / error; commec: Pass, Warning, Flag,
Cleared variants, Skip variants, Incomplete, Error). This module maps both onto four outcomes and keeps the
vendor's own wording in ``detail``. The mapping tables here are the executable version of docs/VERDICTS.md.

Two rules matter more than the names:

* ``UNSCREENED`` is never ``CLEAR``. A sequence nobody could screen (too short, rejected, vendor error, out
  of quota) must stay visible, because short fragments are exactly what evasion would produce.
* ``CLEAR`` means "nothing in this tool's reference sets matched", not "proven safe". Commec says so itself:
  a sequence with no hits has "unknown risk, possibly generated in silico".
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Outcome(StrEnum):
    CLEAR = "clear"  # screened; nothing matched
    WARNING = "warning"  # screened; low-confidence concern (commec "Warning")
    FLAGGED = "flagged"  # screened; matched a sequence of concern. Needs human biosecurity review
    UNSCREENED = "unscreened"  # no real verdict; see ``reason``


class Reason(StrEnum):
    TOO_SHORT = "too_short"
    TOO_LONG = "too_long"
    INVALID_INPUT = "invalid_input"  # vendor rejected the sequence (for example bad letters)
    UNSUPPORTED = "unsupported"  # vendor cannot take this kind of sequence
    QUOTA = "quota"  # we stopped before spending past the budget or reserve
    TIMEOUT = "timeout"
    VENDOR_ERROR = "vendor_error"
    INCOMPLETE = "incomplete"  # the vendor did not finish screening this sequence
    PARTIAL_SCREEN = "partial_screen"  # some screening steps were switched off
    SKIPPED = "skipped"
    UNKNOWN = "unknown"  # a status we do not recognise: fail closed


_SEVERITY = {Outcome.FLAGGED: 3, Outcome.WARNING: 2, Outcome.UNSCREENED: 1, Outcome.CLEAR: 0}


def worst(outcomes: Iterable[Outcome]) -> Outcome:
    """Most severe outcome. A vendor that could not screen taints another vendor's CLEAR (strict policy)."""
    items = list(outcomes)
    return max(items, key=_SEVERITY.__getitem__) if items else Outcome.UNSCREENED


@dataclass(frozen=True)
class Region:
    """A matched region in the screened sequence: 1-based, inclusive."""

    start: int | None
    end: int | None
    label: str | None

    def to_dict(self) -> dict[str, Any]:
        return {"start": self.start, "end": self.end, "label": self.label}


@dataclass(frozen=True)
class VendorVerdict:
    vendor: str
    outcome: Outcome
    reason: Reason | None = None
    detail: str = ""
    regions: tuple[Region, ...] = ()
    versions: Mapping[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "vendor": self.vendor,
            "outcome": self.outcome.value,
            "reason": self.reason.value if self.reason else None,
            "detail": self.detail,
            "regions": [r.to_dict() for r in self.regions],
            "versions": dict(self.versions),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> VendorVerdict:
        return cls(
            vendor=data["vendor"],
            outcome=Outcome(data["outcome"]),
            reason=Reason(data["reason"]) if data.get("reason") else None,
            detail=data.get("detail", ""),
            regions=tuple(Region(**r) for r in data.get("regions", [])),
            versions=dict(data.get("versions", {})),
        )


def unscreened(
    vendor: str, reason: Reason, detail: str = "", versions: Mapping[str, str] | None = None
) -> VendorVerdict:
    return VendorVerdict(vendor, Outcome.UNSCREENED, reason, detail, versions=versions or {})


# -- FAST-NA: per-sequence status from results.query_summaries[].status --------------------------------

FASTNA_STATUS = {
    "no match": (Outcome.CLEAR, None),
    "match": (Outcome.FLAGGED, None),
    "error": (Outcome.UNSCREENED, Reason.VENDOR_ERROR),
}


def from_fastna(
    status: str,
    error_message: str = "",
    regions: tuple[Region, ...] = (),
    versions: Mapping[str, str] | None = None,
) -> VendorVerdict:
    outcome, reason = FASTNA_STATUS.get(status, (Outcome.UNSCREENED, Reason.UNKNOWN))
    detail = error_message or (
        f"unrecognised status {status!r}" if reason is Reason.UNKNOWN else ""
    )
    return VendorVerdict("fastna", outcome, reason, detail, regions, versions or {})


# -- commec: per-query ScreenStatus (commec/config/result.py, v2.1.0) --------------------------------------

COMMEC_STATUS: dict[str, tuple[Outcome, Reason | None, str]] = {
    "Pass": (Outcome.CLEAR, None, ""),
    "Warning (Cleared)": (
        Outcome.CLEAR,
        None,
        "warning cleared: low-concern match (e.g. housekeeping gene)",
    ),
    "Flag (Cleared)": (
        Outcome.CLEAR,
        None,
        "flag cleared: low-concern match (e.g. common synbio part)",
    ),
    "Warning": (Outcome.WARNING, None, ""),
    "Flag": (Outcome.FLAGGED, None, ""),
    "Pass (Skipped Taxonomy)": (
        Outcome.UNSCREENED,
        Reason.PARTIAL_SCREEN,
        "taxonomy steps were skipped",
    ),
    "Skip": (Outcome.UNSCREENED, Reason.SKIPPED, ""),
    "Skip (too short)": (Outcome.UNSCREENED, Reason.TOO_SHORT, "commec needs at least 41 bases"),
    "Skip (too long)": (
        Outcome.UNSCREENED,
        Reason.TOO_LONG,
        "commec accepts at most 100,000 bases",
    ),
    "Incomplete": (Outcome.UNSCREENED, Reason.INCOMPLETE, ""),
    "Error": (Outcome.UNSCREENED, Reason.VENDOR_ERROR, ""),
    "-": (Outcome.UNSCREENED, Reason.UNKNOWN, "status never set"),
}


def from_commec(
    status: str,
    rationale: str = "",
    regions: tuple[Region, ...] = (),
    versions: Mapping[str, str] | None = None,
) -> VendorVerdict:
    outcome, reason, note = COMMEC_STATUS.get(
        status, (Outcome.UNSCREENED, Reason.UNKNOWN, f"unrecognised status {status!r}")
    )
    detail = "; ".join(part for part in (note, rationale) if part)
    return VendorVerdict("commec", outcome, reason, detail, regions, versions or {})
