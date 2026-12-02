"""Minimal FASTA reading and writing (no third-party dependency)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from .models import QuerySequence


def parse_fasta(text: str) -> list[QuerySequence]:
    """Parse FASTA text. The id is the first whitespace-delimited token of each header line.

    Raises ``ValueError`` for sequence data before a header, an empty header id, an empty record,
    or a repeated id (results are keyed by id, so repeats would be ambiguous).
    """
    records: list[QuerySequence] = []
    seen: set[str] = set()
    current_id: str | None = None
    parts: list[str] = []

    def finish() -> None:
        if current_id is None:
            return
        sequence = "".join(parts)
        if not sequence:
            raise ValueError(f"FASTA record {current_id!r} has no sequence")
        if current_id in seen:
            raise ValueError(f"FASTA id {current_id!r} appears more than once")
        seen.add(current_id)
        records.append(QuerySequence(current_id, sequence))

    for number, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        if line.startswith(">"):
            finish()
            header = line[1:].split(maxsplit=1)
            if not header:
                raise ValueError(f"FASTA header on line {number} has no id")
            current_id, parts = header[0], []
        else:
            if current_id is None:
                raise ValueError(f"FASTA line {number} has sequence data before any header")
            parts.append("".join(line.split()))
    finish()
    return records


def read_fasta(path: str | Path) -> list[QuerySequence]:
    return parse_fasta(Path(path).read_text(encoding="utf8"))


def format_fasta(records: Iterable[QuerySequence], width: int = 70) -> str:
    lines: list[str] = []
    for record in records:
        lines.append(f">{record.id}")
        lines.extend(record.sequence[i : i + width] for i in range(0, len(record.sequence), width))
    return "\n".join(lines) + "\n"
