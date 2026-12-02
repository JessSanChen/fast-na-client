"""FAST-NA Cloud adapter."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

from fastna_client import (
    FastNAClient,
    FastNAError,
    InvalidInputError,
    QuerySequence,
    RateLimitedError,
    ScanResult,
    ScanTimeoutError,
    SubmissionStateUnknown,
)

from ..verdicts import Reason, Region, VendorVerdict, from_fastna, unscreened
from .base import Limits

log = logging.getLogger("seqscreen")

# Evan's wrapper caps requests at 20 sequences. The real server limit is unknown, so this is conservative.
DEFAULT_MAX_SEQUENCES_PER_REQUEST = 20


class FastNAScreener:
    name = "fastna"

    def __init__(
        self,
        client: FastNAClient,
        *,
        reserve: int = 10,
        max_sequences_per_request: int = DEFAULT_MAX_SEQUENCES_PER_REQUEST,
        scan_timeout: float = 300.0,
        archive_dir: str | Path | None = None,
    ):
        self._client = client
        self._reserve = reserve
        self._max_sequences = max_sequences_per_request
        self._timeout = scan_timeout
        self._archive_dir = archive_dir
        self._bases_per_request: int | None = None
        self._remaining: int | None = None

    @property
    def limits(self) -> Limits:
        return Limits(
            accepts=frozenset({"dna"}),
            min_length=1,  # the server's minimum is unknown (open question for Jake)
            max_length=self._bases_per_request,
            max_bases_per_request=self._bases_per_request,
            max_sequences_per_request=self._max_sequences,
        )

    def refresh(self) -> None:
        report = self._client.usage()
        bases = report.find("bases", "per-request")
        weekly = report.find("sequences", "weekly")
        self._bases_per_request = bases.limit if bases else None
        self._remaining = weekly.remaining if weekly else None

    def budget(self) -> int | None:
        if self._remaining is None:
            return 0  # unknown quota: fail closed rather than spend blindly
        return max(self._remaining - self._reserve, 0)

    def screen(self, records: Sequence[QuerySequence]) -> dict[str, VendorVerdict]:
        ids = [r.id for r in records]
        try:
            result = self._client.scan(
                records, timeout=self._timeout, archive_dir=self._archive_dir
            )
        except InvalidInputError as exc:
            return self._after_rejection(records, exc)
        except ScanTimeoutError as exc:
            return self._all(ids, Reason.TIMEOUT, str(exc))
        except RateLimitedError as exc:
            return self._all(
                ids,
                Reason.VENDOR_ERROR,
                f"rate limited (frequency, quota or pending requests): {exc}",
            )
        except SubmissionStateUnknown as exc:
            return self._all(
                ids, Reason.VENDOR_ERROR, f"submission state unknown, may have used quota: {exc}"
            )
        except FastNAError as exc:
            return self._all(ids, Reason.VENDOR_ERROR, str(exc))
        usage = self._client.last_usage
        weekly = usage.find("sequences", "weekly") if usage else None
        if weekly and weekly.remaining is not None:
            self._remaining = weekly.remaining
        elif self._remaining is not None:
            self._remaining = max(self._remaining - len(records), 0)
        return self._map(result, ids)

    # -- helpers --------------------------------------------------------------------------------------

    def _all(self, ids: Sequence[str], reason: Reason, detail: str) -> dict[str, VendorVerdict]:
        return {i: unscreened(self.name, reason, detail) for i in ids}

    def _map(self, result: ScanResult, ids: Sequence[str]) -> dict[str, VendorVerdict]:
        versions = {
            "rule_set": result.rule_set_version or "",
            "software": result.software_version or "",
        }
        out: dict[str, VendorVerdict] = {}
        for verdict in result.verdicts:
            regions = tuple(
                Region(r.query_start, r.query_end, r.cluster_description) for r in verdict.regions
            )
            out[verdict.query_id] = from_fastna(
                verdict.status, verdict.error_message, regions, versions
            )
        for missing in set(ids) - set(out):
            out[missing] = unscreened(self.name, Reason.UNKNOWN, "no verdict in reply", versions)
        if result.results_status != "completed":
            detail = result.error_message or f"results status {result.results_status!r}"
            for key in list(out):
                if out[key].outcome.value != "unscreened":
                    out[key] = unscreened(self.name, Reason.VENDOR_ERROR, detail, versions)
        return out

    def _after_rejection(
        self, records: Sequence[QuerySequence], exc: InvalidInputError
    ) -> dict[str, VendorVerdict]:
        """One bad sequence rejects the whole request. Mark the named ones, then screen the rest once."""
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        bad = {rid for rid in detail if rid in {r.id for r in records}}
        if not bad:
            return self._all([r.id for r in records], Reason.INVALID_INPUT, str(exc.detail))
        out = {
            rid: unscreened(self.name, Reason.INVALID_INPUT, "; ".join(map(str, detail[rid])))
            for rid in bad
        }
        rest = [r for r in records if r.id not in bad]
        if rest:
            out.update(self.screen(rest))
        return out
