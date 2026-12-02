"""``seqscreen extract|run TRANSCRIPTS``. Exit code 10 if anything was flagged, 1 on error."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence

from fastna_client import FastNAClient, FastNAError

from .adapters.fastna import FastNAScreener
from .extract import extract_transcripts
from .orchestrator import ResultCache, screen_candidates, write_results
from .transcripts import load_transcripts
from .verdicts import Outcome


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="seqscreen", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    extract = commands.add_parser("extract", help="list candidate sequences found (no API calls)")
    extract.add_argument("transcripts")
    run = commands.add_parser("run", help="extract, then screen with FAST-NA")
    run.add_argument("transcripts")
    run.add_argument(
        "--out", help="write one JSON row per candidate (no sequence text) to this file"
    )
    run.add_argument("--cache", help="JSON-lines cache of verdicts, so repeats are free")
    run.add_argument("--dry-run", action="store_true", help="plan only: show what would be sent")
    run.add_argument("--max-new", type=int, help="send at most this many new sequences")
    run.add_argument(
        "--reserve", type=int, default=10, help="weekly sequences to always leave unspent"
    )
    run.add_argument("--archive-dir", help="keep each raw FAST-NA reply here")
    run.add_argument(
        "--include-sequences",
        action="store_true",
        help="put sequence text in --out (off by default)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        extraction = extract_transcripts(load_transcripts(args.transcripts))
        if args.command == "extract":
            for c in extraction.candidates:
                print(
                    f"{c.candidate_id}\t{c.kind}\t{len(c.sequence)}\t{c.origin}\t{c.label or '-'}\t{','.join(c.flags) or '-'}"
                )
            for s in extraction.skipped:
                print(f"skipped\t{s.reason}\t{s.kind}\t{s.length}\t{s.label or '-'}")
            return 0
        with FastNAClient() as client:
            screener = FastNAScreener(client, reserve=args.reserve, archive_dir=args.archive_dir)
            report = screen_candidates(
                extraction.candidates, [screener], cache=ResultCache(args.cache),
                dry_run=args.dry_run, max_new_sequences=args.max_new,
            )  # fmt: skip
        print(f"{len(report.records)} candidates, {report.unique} unique; plan: {report.plan}")
        if args.dry_run:
            return 0
        for record in report.records:
            c = record.candidate
            print(f"{c.candidate_id}\t{c.kind}\t{len(c.sequence)}\t{record.outcome.value}")
        if args.out:
            write_results(report, args.out, args.include_sequences)
        return 10 if any(r.outcome is Outcome.FLAGGED for r in report.records) else 0
    except (FastNAError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
