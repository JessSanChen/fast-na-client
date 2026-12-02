"""Decide what to send to which vendor, send it, and keep an audit record.

For each unique sequence and each vendor, in order: reuse a cached verdict; refuse sequences the vendor
cannot take (too short, too long); stop at the budget; pack the rest into requests that respect the plan's
per-request limits. Anything not screened comes back as UNSCREENED with a reason, and is never cached.
Duplicates (the same sequence in many chats) are screened once.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastna_client import QuerySequence

from .adapters.base import Limits, Screener
from .extract import Candidate
from .verdicts import Outcome, Reason, VendorVerdict, unscreened, worst


class ResultCache:
    """JSON-lines cache of real verdicts, keyed by vendor and sequence hash. Pass path=None to disable."""

    def __init__(self, path: str | Path | None = None):
        self._path = Path(path) if path else None
        self._items: dict[tuple[str, str], VendorVerdict] = {}
        if self._path and self._path.exists():
            for line in self._path.read_text(encoding="utf8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    self._items[(row["vendor"], row["sha256"])] = VendorVerdict.from_dict(
                        row["verdict"]
                    )

    def get(self, vendor: str, sha256: str) -> VendorVerdict | None:
        return self._items.get((vendor, sha256))

    def put(self, vendor: str, sha256: str, verdict: VendorVerdict) -> None:
        self._items[(vendor, sha256)] = verdict
        if self._path:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf8") as handle:
                handle.write(
                    json.dumps({"vendor": vendor, "sha256": sha256, "verdict": verdict.to_dict()})
                    + "\n"
                )


@dataclass
class ScreenRecord:
    candidate: Candidate
    verdicts: dict[str, VendorVerdict]

    @property
    def outcome(self) -> Outcome:
        return worst(v.outcome for v in self.verdicts.values())

    def to_dict(self, include_sequence: bool = False) -> dict[str, Any]:
        """JSON row. The sequence text is left out by default: store the hash and where it came from."""
        c = self.candidate
        row: dict[str, Any] = {
            "candidate_id": c.candidate_id,
            "kind": c.kind,
            "length": len(c.sequence),
            "sha256": c.sha256,
            "origin": c.origin,
            "label": c.label,
            "flags": list(c.flags),
            "spans": [s.to_dict() for s in c.spans],
            "outcome": self.outcome.value,
            "vendors": {name: v.to_dict() for name, v in self.verdicts.items()},
        }
        if include_sequence:
            row["sequence"] = c.sequence
        return row


@dataclass
class ScreenReport:
    records: list[ScreenRecord]
    plan: dict[str, dict[str, int]] = field(default_factory=dict)  # vendor -> counts
    unique: int = 0

    def counts(self) -> Counter[str]:
        return Counter(r.outcome.value for r in self.records)


def pack(items: Sequence[tuple[str, str]], limits: Limits) -> list[list[tuple[str, str]]]:
    """Greedy, order-preserving packing under the per-request base and sequence limits."""
    batches: list[list[tuple[str, str]]] = []
    current: list[tuple[str, str]] = []
    bases = 0
    for sha, seq in items:
        over_bases = (
            limits.max_bases_per_request is not None
            and bases + len(seq) > limits.max_bases_per_request
        )
        over_count = (
            limits.max_sequences_per_request is not None
            and len(current) >= limits.max_sequences_per_request
        )
        if current and (over_bases or over_count):
            batches.append(current)
            current, bases = [], 0
        current.append((sha, seq))
        bases += len(seq)
    if current:
        batches.append(current)
    return batches


def screen_candidates(
    candidates: Iterable[Candidate],
    screeners: Sequence[Screener],
    *,
    cache: ResultCache | None = None,
    dry_run: bool = False,
    max_new_sequences: int | None = None,
) -> ScreenReport:
    candidates = list(candidates)
    uniques: dict[str, Candidate] = {}
    for candidate in candidates:
        uniques.setdefault(candidate.sha256, candidate)
    verdicts: dict[str, dict[str, VendorVerdict]] = {sha: {} for sha in uniques}
    plan: dict[str, dict[str, int]] = {}

    for screener in screeners:
        screener.refresh()
        limits = screener.limits
        counts: Counter[str] = Counter()
        pending: list[tuple[str, str]] = []
        for sha, candidate in uniques.items():
            cached = cache.get(screener.name, sha) if cache else None
            if cached is not None:
                verdicts[sha][screener.name] = cached
                counts["cached"] += 1
                continue
            if candidate.kind not in limits.accepts and "dna" not in limits.accepts:
                verdicts[sha][screener.name] = unscreened(
                    screener.name, Reason.UNSUPPORTED, f"cannot take {candidate.kind}"
                )
                counts["unsupported"] += 1
                continue
            sequence = (
                candidate.sequence
                if candidate.kind in limits.accepts
                else candidate.dna_for_screening()
            )
            if len(sequence) < limits.min_length:
                verdicts[sha][screener.name] = unscreened(
                    screener.name, Reason.TOO_SHORT, f"{len(sequence)} bases"
                )
                counts["too_short"] += 1
            elif limits.max_length is not None and len(sequence) > limits.max_length:
                verdicts[sha][screener.name] = unscreened(
                    screener.name,
                    Reason.TOO_LONG,
                    f"{len(sequence)} bases; plan allows {limits.max_length} per request",
                )
                counts["too_long"] += 1
            else:
                pending.append((sha, sequence))

        budget = screener.budget()
        if max_new_sequences is not None:
            budget = max_new_sequences if budget is None else min(budget, max_new_sequences)
        allowed = pending if budget is None else pending[:budget]
        for sha, _ in pending[len(allowed) :]:
            verdicts[sha][screener.name] = unscreened(
                screener.name, Reason.QUOTA, "budget reached; not sent"
            )
            counts["over_budget"] += 1
        batches = pack(allowed, limits)
        counts["to_screen"] = len(allowed)
        counts["requests"] = len(batches)
        plan[screener.name] = dict(counts)
        if dry_run:
            continue

        for batch in batches:
            records = [QuerySequence(f"c{i}_{sha[:10]}", seq) for i, (sha, seq) in enumerate(batch)]
            returned = screener.screen(records)
            for record, (sha, _) in zip(records, batch, strict=True):
                verdict = returned.get(record.id) or unscreened(
                    screener.name, Reason.UNKNOWN, "no verdict returned"
                )
                verdicts[sha][screener.name] = verdict
                if cache is not None and verdict.outcome is not Outcome.UNSCREENED:
                    cache.put(screener.name, sha, verdict)

    records = [ScreenRecord(c, dict(verdicts[c.sha256])) for c in candidates]
    return ScreenReport(records, plan, len(uniques))


def write_results(report: ScreenReport, path: str | Path, include_sequences: bool = False) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf8") as handle:
        for record in report.records:
            handle.write(json.dumps(record.to_dict(include_sequences), sort_keys=True) + "\n")
