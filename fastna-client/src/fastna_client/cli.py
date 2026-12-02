"""Command line: ``fastna-cloud health | usage | scan FASTA...``.

Exit codes: 0 all sequences screened and clear; 10 at least one sequence flagged; 11 some sequence could
not be screened (not a clean result); 1 any error.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence

from . import errors
from .client import DEFAULT_BASE_URL, FastNAClient
from .fasta import read_fasta

EXIT_OK, EXIT_ERROR, EXIT_FLAGGED, EXIT_UNSCREENED = 0, 1, 10, 11


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fastna-cloud", description="Screen sequences with FAST-NA Cloud."
    )
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("-d", "--debug", action="store_true")
    shared.add_argument("-u", "--url", default=DEFAULT_BASE_URL)
    shared.add_argument(
        "--min-interval", type=float, default=5.0, help="seconds between calls (docs: 5)"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("health", parents=[shared])
    commands.add_parser("usage", parents=[shared])
    scan = commands.add_parser("scan", parents=[shared])
    scan.add_argument("fasta", nargs="+", metavar="FASTA_FILE")
    scan.add_argument(
        "--archive-dir", help="write each raw result here before deleting it from the server"
    )
    scan.add_argument("--timeout", type=float, default=300.0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO, format="%(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.DEBUG if args.debug else logging.WARNING)
    try:
        with FastNAClient(base_url=args.url, min_interval=args.min_interval) as client:
            if args.command == "health":
                print(client.health())
                return EXIT_OK
            if args.command == "usage":
                report = client.usage()
                print(f"plan: {report.plan}")
                for item in report.limits:
                    print(
                        f"  {item.category} {item.period}: used {item.used} of {item.limit} (reset {item.reset_at})"
                    )
                return EXIT_OK
            worst = EXIT_OK
            for path in args.fasta:
                result = client.scan(
                    read_fasta(path), timeout=args.timeout, archive_dir=args.archive_dir
                )
                print(
                    f"{path}: rule set {result.rule_set_version}, software {result.software_version}"
                )
                for verdict in result.verdicts:
                    print(f"  {verdict.query_id}\t{verdict.status}")
                    for region in verdict.regions:
                        print(
                            f"    {region.query_start}-{region.query_end}\t{region.cluster_description}"
                        )
                if result.flagged:
                    worst = max(worst, EXIT_FLAGGED)
                elif not result.all_screened:
                    worst = max(worst, EXIT_UNSCREENED)
            return worst
    except (errors.FastNAError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
