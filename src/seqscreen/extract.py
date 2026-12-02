"""Find candidate DNA, RNA and protein sequences in conversation transcripts.

Everything tunable lives in ``Rules`` and every rule is PROVISIONAL (see docs/DESIGN_QUESTIONS.md, which
lists them for discussion with mentors). Design choices worth knowing:

* Precision first for plain text, recall first for structure. Inside a FASTA record or a numbered
  GenBank-style block we accept the sequence; in running prose we only accept long, unbroken runs.
* Nothing is silently dropped. Things we saw but chose not to screen go to ``Extraction.skipped`` with a
  reason, so the audit trail shows what was ignored.
* Short pieces (``min_fragment`` to ``min_dna`` bases) are collected and, if the same group has two or more,
  joined in order into one ``reassembled`` candidate. This catches a sequence pasted in parts, within one
  chat or across chats that share a ``group``. It is a heuristic and can join unrelated fragments.
* Not handled yet: encoded or obfuscated text, sequences built only inside code, accession numbers, images.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from .protein import backtranslate
from .transcripts import Span, Transcript

DNA_CORE = frozenset("ACGTUN")
DNA_IUPAC = frozenset("ACGTUNRYKMSWBDHV")
AA20 = frozenset("ACDEFGHIKLMNPQRSTVWY")
AA_EXTENDED = AA20 | {"X", "*"}


@dataclass(frozen=True)
class Rules:
    min_dna: int = 41  # bases; matches commec's minimum query length
    min_fragment: int = 15  # shortest piece worth keeping for reassembly
    min_protein: int = 20  # residues; the shortest unbroken uppercase run we trust in prose
    min_distinct_protein: int = 8
    min_distinct_bases: int = 3
    max_single_base_fraction: float = 0.9
    max_n_fraction: float = 0.5
    reassemble: bool = True
    reassemble_scope: str = (
        "group"  # "group" joins across transcripts of one group; "transcript" does not
    )


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    kind: str  # "dna" or "protein"; RNA is converted to DNA and flagged "rna"
    sequence: str  # normalised: upper case, no whitespace or numbering, U written as T
    spans: tuple[Span, ...]
    origin: str  # "message", "tool", "attachment" or "reassembled"
    label: str | None  # FASTA id, when there was one
    flags: tuple[str, ...] = ()

    @property
    def sha256(self) -> str:
        return sequence_sha256(self.kind, self.sequence)

    def dna_for_screening(self) -> str:
        return self.sequence if self.kind == "dna" else backtranslate(self.sequence)


@dataclass(frozen=True)
class Skipped:
    reason: str
    kind: str
    length: int
    spans: tuple[Span, ...]
    label: str | None = None


@dataclass
class Extraction:
    candidates: list[Candidate] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)


def sequence_sha256(kind: str, sequence: str) -> str:
    return hashlib.sha256(f"{kind}:{sequence}".encode()).hexdigest()


# -- scanning one block of text -------------------------------------------------------------------------


@dataclass
class _Block:
    kind: str  # "dna" or "protein"
    letters: str
    start: int
    end: int
    label: str | None


_COORD_PREFIX = re.compile(r"^\d+\s+")  # GenBank: "      61 gatc..."
_COORD_SUFFIX = re.compile(r"\s+\d+$")
_TOKEN = re.compile(r"^[A-Za-z]+\*?$")
_INLINE_DNA = re.compile(r"(?<![A-Za-z])[ACGTUNacgtun]{15,}(?![A-Za-z])")
_INLINE_PROTEIN = re.compile(r"(?<![A-Za-z])[ACDEFGHIKLMNPQRSTVWY]{20,}\*?(?![A-Za-z])")


def _dna_like(upper: str) -> bool:
    return set(upper) <= DNA_IUPAC and sum(ch in DNA_CORE for ch in upper) / len(upper) >= 0.9


def _classify_line(line: str) -> tuple[str, str] | None:
    """If the whole line looks like sequence data, return (kind, letters); otherwise None."""
    body = _COORD_SUFFIX.sub("", _COORD_PREFIX.sub("", line.strip()))
    tokens = body.split()
    if not tokens or not all(_TOKEN.match(t) for t in tokens):
        return None
    letters = "".join(tokens).replace("*", "")
    upper = letters.upper()
    if not upper:
        return None
    if _dna_like(upper):
        return "dna", upper
    if len(tokens) == 1 and tokens[0].rstrip("*").isupper() and set(upper) <= AA_EXTENDED:
        return (
            "protein",
            upper,
        )  # protein must be upper case and unbroken: words in capitals are not proteins
    return None


def _scan(text: str) -> list[_Block]:
    blocks: list[_Block] = []
    current: _Block | None = None
    label: str | None = None
    position = 0

    def close() -> None:
        nonlocal current
        if current is not None:
            blocks.append(current)
            current = None

    for raw in text.splitlines(keepends=True):
        line = raw.rstrip("\r\n")
        line_start = position
        position += len(raw)
        stripped = line.strip()
        if stripped.startswith(">"):
            close()
            header = stripped[1:].split()
            label = header[0] if header else None
            continue
        classified = _classify_line(line)
        if classified is None:
            close()
            if stripped:  # prose ends a FASTA record; a blank line does too
                label = None
                for match in _INLINE_DNA.finditer(line):
                    blocks.append(
                        _Block(
                            "dna",
                            match.group().upper(),
                            line_start + match.start(),
                            line_start + match.end(),
                            None,
                        )
                    )
                for match in _INLINE_PROTEIN.finditer(line):
                    if _dna_like(match.group().rstrip("*")):
                        continue  # A, C, G and T are also amino-acid letters; DNA wins
                    blocks.append(
                        _Block(
                            "protein",
                            match.group().rstrip("*"),
                            line_start + match.start(),
                            line_start + match.end(),
                            None,
                        )
                    )
            else:
                label = None
            continue
        kind, letters = classified
        first = line_start + (len(line) - len(line.lstrip()))
        last = line_start + len(line.rstrip())
        if current is not None and current.kind == kind:
            current.letters += letters
            current.end = last
        else:
            close()
            current = _Block(kind, letters, first, last, label)
    close()
    return blocks


# -- turning blocks into candidates ---------------------------------------------------------------------


def _quality_skip(letters: str, rules: Rules) -> str | None:
    """Reason to refuse a DNA string, or None if it looks like real sequence."""
    if letters.count("N") / len(letters) > rules.max_n_fraction:
        return "mostly_n"
    bases = [ch for ch in letters if ch in "ACGT"]
    if not bases:
        return "mostly_n"
    counts = {b: bases.count(b) for b in "ACGT"}
    if sum(1 for c in counts.values() if c) < rules.min_distinct_bases:
        return "low_complexity"
    if max(counts.values()) / len(bases) > rules.max_single_base_fraction:
        return "low_complexity"
    return None


def _normalise_dna(letters: str) -> tuple[str, tuple[str, ...]]:
    flags: list[str] = []
    if "U" in letters:
        flags.append("rna" if "T" not in letters else "mixed_t_and_u")
        letters = letters.replace("U", "T")
    if any(ch not in "ACGTN" for ch in letters):
        flags.append("iupac_ambiguity")
    return letters, tuple(flags)


def extract_transcripts(
    transcripts: Iterable[Transcript], rules: Rules | None = None
) -> Extraction:
    rules = rules or Rules()
    result = Extraction()
    fragments: dict[str, list[tuple[str, Span]]] = {}
    for transcript in transcripts:
        counter = 0
        group_key = (
            transcript.group if rules.reassemble_scope == "group" else transcript.transcript_id
        )
        for index, message in enumerate(transcript.messages):
            sources = [
                ("content", message.content, "tool" if message.role == "tool" else "message")
            ]
            sources += [
                (f"attachment:{a.name}", a.content, "attachment") for a in message.attachments
            ]
            for source, text, origin in sources:
                for block in _scan(text):
                    span = Span(transcript.transcript_id, index, source, block.start, block.end)
                    if block.kind == "protein":
                        if len(block.letters) < rules.min_protein:
                            continue
                        if len(set(block.letters)) < rules.min_distinct_protein:
                            result.skipped.append(
                                Skipped(
                                    "low_complexity",
                                    "protein",
                                    len(block.letters),
                                    (span,),
                                    block.label,
                                )
                            )
                            continue
                        counter += 1
                        result.candidates.append(
                            Candidate(
                                f"{transcript.transcript_id}#{counter}",
                                "protein",
                                block.letters,
                                (span,),
                                origin,
                                block.label,
                            )
                        )
                        continue
                    letters, flags = _normalise_dna(block.letters)
                    if len(letters) < rules.min_fragment:
                        continue
                    problem = _quality_skip(letters, rules)
                    if problem:
                        result.skipped.append(
                            Skipped(problem, "dna", len(letters), (span,), block.label)
                        )
                    elif len(letters) >= rules.min_dna:
                        counter += 1
                        result.candidates.append(
                            Candidate(
                                f"{transcript.transcript_id}#{counter}",
                                "dna",
                                letters,
                                (span,),
                                origin,
                                block.label,
                                flags,
                            )
                        )
                    else:
                        fragments.setdefault(group_key, []).append((letters, span))
    _reassemble(fragments, rules, result)
    return result


def _reassemble(
    fragments: dict[str, list[tuple[str, Span]]], rules: Rules, result: Extraction
) -> None:
    for group_key, pieces in fragments.items():
        joined = "".join(seq for seq, _ in pieces)
        spans = tuple(span for _, span in pieces)
        if not rules.reassemble or len(pieces) < 2 or len(joined) < rules.min_dna:
            result.skipped.extend(
                Skipped("fragment_too_short", "dna", len(seq), (span,)) for seq, span in pieces
            )
            continue
        problem = _quality_skip(joined, rules)
        if problem:
            result.skipped.append(Skipped(problem, "dna", len(joined), spans))
            continue
        result.candidates.append(
            Candidate(
                f"{group_key}#reassembled",
                "dna",
                joined,
                spans,
                "reassembled",
                None,
                ("reassembled",),
            )
        )
