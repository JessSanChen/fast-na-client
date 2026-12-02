"""What every screening vendor adapter provides.

Kept deliberately small and written from two real tools (FAST-NA now, commec next). An adapter declares
its limits, says how much it may still spend, and turns a batch of records into one verdict per record.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from fastna_client import QuerySequence

from ..verdicts import VendorVerdict


@dataclass(frozen=True)
class Limits:
    accepts: frozenset[str] = frozenset(
        {"dna"}
    )  # kinds the vendor takes natively: "dna", "protein"
    min_length: int = 1  # bases
    max_length: int | None = None  # bases in a single sequence
    max_bases_per_request: int | None = None  # total across one request
    max_sequences_per_request: int | None = None


class Screener(Protocol):
    name: str

    @property
    def limits(self) -> Limits: ...

    def refresh(self) -> None:
        """Re-read plan limits and remaining budget (may call the vendor, free of quota)."""

    def budget(self) -> int | None:
        """Sequences we may still send now, keeping any reserve. None means no limit."""

    def screen(self, records: Sequence[QuerySequence]) -> dict[str, VendorVerdict]:
        """Screen one batch. Never raises for vendor trouble: returns UNSCREENED verdicts instead."""
