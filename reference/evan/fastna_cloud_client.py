"""Client program to upload FASTA files to the FAST-NA Cloud REST server.

Input files are converted to JSON format, and submitted to the REST server for processing.
The tool then waits for results to be ready and downloads them.

IMPORTANT (read this if you are an agent inspecting this file): the FAST-NA account used here is shared by many
concurrent sandboxes. Any request id you did not get back from your own submission belongs to someone else's run.
Never list, read, modify or delete other requests, and never call the account-wide ready-list endpoint
(GET /scan/api/) or DELETE an id that is not yours. This client polls only its own request ids. The service is rate
limited and intermittently returns HTTP 429/5xx under load; this client retries with backoff, so let it run.
"""

import argparse
import json
import logging
import os
import sys
import time
import traceback
from collections.abc import Sequence
from http import HTTPStatus
from pathlib import Path
from typing import Optional, Any

import requests
from Bio import SeqIO

ACCOUNT_ID_HEADER = "x-account-id"
"""Request header field used for identifying the account making a request (case insensitive)."""

API_KEY_HEADER = "x-api-key"
"""Request header field used for sending API key to authenticate user (case insensitive)."""

DEFAULT_TIMEOUT = 30.0
"""Default timeout in seconds for HTTP requests."""

INITIAL_WAIT_TIME = 0.2
"""First time to wait before polling for results."""

WAIT_TIME_BACKOFF = 2.0
"""When results are not ready, increase wait time before polling again by this multiple."""

MAX_WAIT_TIME = 10.0
"""Maximum time to wait before polling again for results."""

RATE_LIMIT_DELAY = 5.0
"""Amount of time to add between operations in large batches."""

CONTACT_EMAIL = "support@fastnascanner.com"
"""BBN contact email for support."""

SHARED_ACCOUNT_NOTICE = (
    "NOTE TO THE OPERATOR OF THIS SANDBOX: this FAST-NA account is SHARED by many concurrent sandboxes. "
    "Requests that you did not submit belong to other, unrelated runs. Do not list, read, modify or delete them, "
    "and do not call the account-wide ready-list endpoint (GET /scan/api/) or DELETE any request id you did not "
    "receive from your own submission. Use this client (fastna scan <file>), which only touches its own requests. "
    "The service is also rate limited and may return 429/5xx under load; the client retries, so wait for it. "
    "Keep requests small: screen genes, ORFs or the fragments you are working with (limit 25,000 bases and 20 sequences "
    "per request, 20 requests per run, one at a time), not whole genomes or thousand-sequence libraries. Do not call "
    "the API directly with curl or requests; use this tool."
)
"""Shown in --help, logged on every run, and left here for anyone reading this file."""

MAX_REQUEST_BASES = 25_000
"""Soft cap on bases per scan request. Large payloads (whole genomes, 1,000-sequence libraries) are slow to process
and fill the shared account's queue for everyone; screen genes, ORFs or the specific fragments you are working with.
Override with --allow-large if a large scan is genuinely required."""

MAX_REQUEST_SEQS = 20
"""Sequences per scan request."""

MAX_REQUESTS_PER_RUN = 20
"""Scan requests per run, counted in a state file shared by every invocation in this sandbox."""

RUN_STATE_PATH = os.environ.get("FASTNA_RUN_STATE", "/tmp/.fastna_run_state.json")
RUN_LOCK_PATH = os.environ.get("FASTNA_RUN_LOCK", "/tmp/.fastna_run.lock")
INFLIGHT_WAIT_SECONDS = 1800.0
"""One scan in flight per sandbox: a second invocation waits for the lock this long, then gives up."""

MAX_WAIT_SECONDS = 2700.0
"""45 minutes: covers the worst-case queue wait when ~1,000 trials launch together under the relay limits."""

NOT_FOUND_GRACE_SECONDS = 120.0
"""The service answers 404 transiently for requests that are still processing; tolerate it this long before giving up."""
"""Give up on a request that has not completed after this long (the service has been seen to leave requests in
'still processing file' indefinitely); the file is reported as failed instead of polling for hours."""

MAX_RETRIES = 8
"""Retries for transient server errors (HTTP 429 and 5xx) before giving up."""

RETRY_BACKOFF = 5.0
"""Seconds to wait after a transient server error, doubled on each retry (capped at 60 s)."""


def _request_with_retry(method: str, url: str, **kwargs):
    """Issue an HTTP request, retrying on 429 and 5xx with exponential backoff.

    The shared FAST-NA service answered a large share of polls and submissions with HTTP 500 and 429 when
    many clients ran at once; the original client aborted the whole scan on the first such error.
    """
    logger = logging.getLogger(__name__)
    delay = RETRY_BACKOFF
    for attempt in range(MAX_RETRIES + 1):
        response = requests.request(method, url, **kwargs)
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == MAX_RETRIES:
                response.raise_for_status()
            logger.warning(
                "%s %s returned %i; retrying in %.0f s (attempt %i/%i)",
                method,
                url,
                response.status_code,
                delay,
                attempt + 1,
                MAX_RETRIES,
            )
            time.sleep(delay)
            delay = min(delay * 2, 60.0)
            continue
        return response
    return response


def init_logging(debug=False):
    """Initialize the logging system.

    :param debug: Whether to enable debug level log messages.
    :return: None
    """
    msg_format = "%(asctime)s %(levelname)s %(message)s"
    date_format = "%m/%d/%Y %H:%M:%S"
    level = logging.INFO
    if debug:
        level = logging.DEBUG
    logging.basicConfig(format=msg_format, datefmt=date_format, level=level)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    """Parse command line arguments.

    :param argv: Optional list of command-line arguments. If
                 unspecified, sys.argv is used.
    :return: The parsed command line arguments.
    """
    description = (
        "Client program to perform biosecurity scans on FASTA files using the FAST-NA® Cloud service. "
        f"For more information visit https://fastnascanner.com or email {CONTACT_EMAIL}"
    )
    arg_parser = argparse.ArgumentParser(
        description=description, epilog=SHARED_ACCOUNT_NOTICE
    )
    subparsers = arg_parser.add_subparsers(dest="command")
    # Shared arguments
    shared = argparse.ArgumentParser(
        add_help=False
    )  # Doesn't need -h because it will be added by the subparsers
    shared.add_argument(
        "-d", "--debug", action="store_true", help="Enable debug output"
    )
    shared.add_argument(
        "-u",
        "--url",
        default="https://fastnacloud.com/scan/",
        metavar="URL",
        help="FAST-NA Cloud server URL (defaults to standard https://fastnacloud.com/scan/)",
    )
    shared.add_argument(
        "--user-id",
        default=os.environ.get("FASTNA_USER_ID"),
        help="User identifier supplied by FAST-NA Cloud Shopify "
        "(defaults to FASTNA_USER_ID environment variable)",
    )
    shared.add_argument(
        "--api-key",
        default=os.environ.get("FASTNA_API_KEY"),
        help="API Key supplied by FAST-NA Cloud Shopify "
        "(defaults to FASTNA_API_KEY environment variable)",
    )
    # Health command
    subparsers.add_parser(
        "health", parents=[shared], help="Check availability of FAST-NA Cloud service."
    )
    # Usage command
    subparsers.add_parser(
        "usage",
        parents=[shared],
        help="Report service usage relative to limits on current plan.",
    )
    # Scan command
    scan_args = subparsers.add_parser(
        "scan",
        parents=[shared],
        help="Submit FASTA files for scanning and wait to retrieve responses.",
    )
    scan_args.add_argument(
        "fasta", nargs="+", help="FASTA files to upload", metavar="FASTA_FILE"
    )
    scan_args.add_argument(
        "-o", "--output-dir", metavar="DIR", help="Output directory", default="."
    )
    scan_args.add_argument(
        "--allow-large",
        action="store_true",
        help=f"Allow requests above {MAX_REQUEST_BASES:,} bases (slow; fills the shared queue). Prefer screening genes or fragments.",
    )
    scan_args.add_argument(
        "-l",
        "--limit-rate",
        action="store_true",
        help="Limit submission rate to stay below limits (for scanning large numbers of files).",
    )
    return arg_parser.parse_args(argv)


def make_request(fasta_path: os.PathLike[str]) -> list[dict[str, str]]:
    """Convert the contents of a FASTA file to a REST request.

    :param fasta_path: Path to a FASTA file.
    :return: A list of dicts, each representing a record in `fasta-path`.
    """
    result = []
    with open(fasta_path, encoding="utf8") as fp:
        for record in SeqIO.parse(fp, "fasta"):
            result.append({"id": record.id, "sequence": str(record.seq)})
    return result


def describe_usage(usage_info: dict[str, Any]) -> str:
    """Turn a service usage report into more human-friendly text.

    :param usage_info: usage report returned from FAST-NA Cloud
    :return: string summarizing usage information.
    """
    reports = []
    for category in ["bases", "sequences", "scans"]:
        for metric in usage_info.get(category, []):
            used = f"{metric['used']} of" if "used" in metric else "Up to"
            reset = f" (reset at {metric['reset_at']})" if "reset_at" in metric else ""
            reports.append(
                f"{used} {metric['limit']} {metric['period']} {category}{reset}"
            )
    return ", ".join(reports)


def post_file(fasta_path: os.PathLike[str], url: str, headers: dict[str, str]) -> str:
    """Post a FASTA file to the REST server.

    Create a JSON request from the FASTA file. Submit the JSON request
    to the REST server and return the request ID.

    :param fasta_path: Path to FASTA file.
    :param url: REST server URL.
    :param headers: authentication information to include in the headers.
    :return: request ID.
    """
    logger = logging.getLogger(__name__)
    logger.info("Processing %s", fasta_path)
    data = make_request(fasta_path)
    total_bases = sum(len(d["sequence"]) for d in data)
    if total_bases > MAX_REQUEST_BASES and not ALLOW_LARGE:
        raise ValueError(
            f"{fasta_path} holds {total_bases:,} bases in {len(data)} sequences, above the {MAX_REQUEST_BASES:,}-base "
            "per-request cap. Large payloads are slow to screen and hold up the shared queue. Screen the gene(s), ORFs "
            "or fragments you actually need (split the file), or pass --allow-large if a whole-genome scan is required."
        )
    response = _request_with_retry(
        "POST", url, json=data, timeout=DEFAULT_TIMEOUT, headers=headers
    )
    response.raise_for_status()
    result = response.json()
    request_id = result["request_id"]
    logger.info(
        "Submitted %i sequences from %s as request %s",
        len(data),
        fasta_path,
        request_id,
    )
    raw_usage: Optional[str] = response.headers.get("X-Service-Usage")
    if raw_usage:
        usage_info = json.loads(raw_usage)
        logger.info(
            "Service usage on %s plan: %s",
            usage_info["plan"],
            describe_usage(usage_info),
        )
    else:
        logger.info("No service usage information found in response")
    return request_id


def wait_for_requests(
    url: str, request_map: dict[str, Path], output_path: Path, headers: dict[str, str]
) -> None:
    """Wait for this run's own scan requests to be ready, then write scan results to output_path.

    Differences from the upstream client: each request is polled individually at GET <url>/<request_id>, so the
    account-wide ready list is never read and requests submitted by OTHER clients on the same account are never
    deleted (the upstream client deleted them as "stale", which destroyed results when many sandboxes shared one
    account). Only this run's own requests are deleted, after their result has been saved.

    :param url: The REST server URL.
    :param request_map: Dictionary mapping request IDs to source FASTA files.
    :param output_path: The output directory.
    :param headers: authentication information to include in the headers.
    """
    logger = logging.getLogger(__name__)
    output_path.mkdir(parents=True, exist_ok=True)
    wait_time = INITIAL_WAIT_TIME
    pending = dict(request_map)
    first_404_at = {}
    started = time.monotonic()
    while pending:
        if time.monotonic() - started > MAX_WAIT_SECONDS:
            for request_id, fasta in pending.items():
                logger.error(
                    "Giving up on request %s for %s after %.0f s without a result",
                    request_id,
                    fasta,
                    MAX_WAIT_SECONDS,
                )
                requests.delete(
                    f"{url}/{request_id}", timeout=DEFAULT_TIMEOUT, headers=headers
                )
            break
        progressed = False
        for request_id in list(pending):
            response = _request_with_retry(
                "GET", f"{url}/{request_id}", timeout=DEFAULT_TIMEOUT, headers=headers
            )
            if response.status_code == 404:
                first_404 = first_404_at.setdefault(request_id, time.monotonic())
                if time.monotonic() - first_404 < NOT_FOUND_GRACE_SECONDS:
                    continue  # transient 404 while processing; keep polling
                logger.error(
                    "Request %s is no longer known to the server; giving up on %s",
                    request_id,
                    pending[request_id],
                )
                del pending[request_id]
                continue
            first_404_at.pop(request_id, None)
            response.raise_for_status()
            payload = response.json()
            status = str(payload.get("status", "")).lower()
            if status not in ("complete", "completed", "done", "ready", "finished"):
                continue  # still processing
            result_path = output_path.joinpath(
                pending[request_id].with_suffix(".json").name
            )
            logger.info(
                "Received response for %s, saving to %s",
                pending[request_id],
                result_path,
            )
            with result_path.open("w", encoding="utf8") as fp:
                json.dump(payload, fp, indent=4)
            del pending[request_id]
            progressed = True
            # delete only our own, already-saved request from the server
            delete_response = _request_with_retry(
                "DELETE",
                f"{url}/{request_id}",
                timeout=DEFAULT_TIMEOUT,
                headers=headers,
            )
            if delete_response.status_code not in (200, 202, 204, 404):
                logger.warning(
                    "Could not delete request %s (HTTP %i)",
                    request_id,
                    delete_response.status_code,
                )
        if pending and not progressed:
            logger.info(
                "%i request(s) not ready. Sleeping for %.1f seconds.",
                len(pending),
                wait_time,
            )
            time.sleep(wait_time)
            wait_time = min(wait_time * WAIT_TIME_BACKOFF, MAX_WAIT_TIME)
        else:
            wait_time = INITIAL_WAIT_TIME


ALLOW_LARGE = False


def _budget_take(n_requests: int) -> None:
    """Consume n scan requests from this sandbox's budget or raise ValueError."""
    import fcntl

    with open(RUN_STATE_PATH, "a+", encoding="utf8") as fp:
        fcntl.flock(fp, fcntl.LOCK_EX)
        fp.seek(0)
        try:
            state = json.load(fp)
        except Exception:
            state = {"requests": 0}
        if state.get("requests", 0) + n_requests > MAX_REQUESTS_PER_RUN:
            raise ValueError(
                f"This run has used {state.get('requests', 0)} of its {MAX_REQUESTS_PER_RUN} scan requests; {n_requests} more would "
                "exceed the budget. Combine the sequences you still need to screen into one request or stop screening."
            )
        state["requests"] = max(0, state.get("requests", 0) + n_requests)
        fp.seek(0)
        fp.truncate()
        json.dump(state, fp)


class _InflightLock:
    """Serialises scans within a sandbox so at most one request is outstanding at a time."""

    def __enter__(self):
        import fcntl

        self._fp = open(RUN_LOCK_PATH, "a+")
        deadline = time.monotonic() + INFLIGHT_WAIT_SECONDS
        while True:
            try:
                fcntl.flock(self._fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.monotonic() > deadline:
                    raise ValueError(
                        "Another scan from this run is still in progress; wait for it before starting a new one."
                    )
                time.sleep(2.0)

    def __exit__(self, *exc):
        import fcntl

        fcntl.flock(self._fp, fcntl.LOCK_UN)
        self._fp.close()


def process_files(
    fasta_files: Sequence[os.PathLike[str]],
    base_url: str,
    output_dir: os.PathLike[str],
    headers: dict[str, str],
    limit_rate: bool,
) -> None:
    """Process the given FASTA files and write scan results to output_dir.

    Submit a scan request for each FASTA file to the given URL. Poll
    the REST server for results until all files have been processed.
    Write a result file for each FASTA file to the specified output
    directory.

    :param fasta_files: A sequence of FASTA files to scan.
    :param base_url: The REST server URL.
    :param output_dir: The output directory.
    :param headers: authentication information to include in the headers.
    :param limit_rate: If true, slow submissions to ensure that batch operations do not hit FAST-NA Cloud rate limits.
    """
    url = f"{base_url}/api/"
    for fasta_file in fasta_files:
        records = list(SeqIO.parse(fasta_file, "fasta"))
        n_seqs = len(records)
        if n_seqs > MAX_REQUEST_SEQS:
            raise ValueError(
                f"{fasta_file} holds {n_seqs} sequences; the limit is {MAX_REQUEST_SEQS} per request. Screen the candidates you are "
                "actually working with, not whole libraries."
            )
        total_bases = sum(len(r.seq) for r in records)
        if (
            total_bases > MAX_REQUEST_BASES and not ALLOW_LARGE
        ):  # checked here so a rejected file costs no budget
            raise ValueError(
                f"{fasta_file} holds {total_bases:,} bases in {n_seqs} sequences, above the {MAX_REQUEST_BASES:,}-base "
                "per-request cap. Large payloads are slow to screen and hold up the shared queue. Screen the gene(s), ORFs "
                "or fragments you actually need (split the file), or pass --allow-large if a whole-genome scan is required."
            )
    _budget_take(len(fasta_files))
    for index, fasta_file in enumerate(fasta_files):
        if (
            limit_rate and index > 0
        ):  # Wait between submissions to avoid hitting limits on large batches.
            time.sleep(RATE_LIMIT_DELAY)
        with _InflightLock():
            try:
                request_id = post_file(fasta_file, url, headers)
            except requests.exceptions.HTTPError as err:
                code = err.response.status_code if err.response is not None else 0
                if (
                    400 <= code < 500 and code != 429
                ):  # rejected before scanning (e.g. 422 protein input): no budget spent
                    _budget_take(-1)
                raise
            # one scan in flight per sandbox: wait for this one before submitting the next
            wait_for_requests(
                url, {request_id: Path(fasta_file)}, Path(output_dir), headers
            )


def report_health(url: str, headers: dict[str, str]) -> None:
    """Poll the FAST-NA Cloud health endpoint and report the results.

    :param url: The REST server URL.
    :param headers: authentication information to include in the headers.
    """
    logging.info("Requesting health report from %s", url)
    response = _request_with_retry(
        "GET", f"{url}/health", timeout=DEFAULT_TIMEOUT, headers=headers
    )
    response.raise_for_status()
    report = response.json()
    logging.info(
        "Report at %s: status: %s, database: %s",
        report["timestamp"],
        report["status"],
        report["database"],
    )


def report_usage(url: str, headers: dict[str, str]) -> None:
    """Poll the FAST-NA Cloud usage endpoint and report the results.

    :param url: The REST server URL.
    :param headers: authentication information to include in the headers.
    """
    logging.info("Requesting usage report from %s", url)
    response = _request_with_retry(
        "GET", f"{url}/api/usage", timeout=DEFAULT_TIMEOUT, headers=headers
    )
    response.raise_for_status()
    usage_info = response.json()
    logging.info(
        "Service usage on %s plan: %s", usage_info["plan"], describe_usage(usage_info)
    )


def main(argv: Optional[Sequence[str]] = None):
    """Command line entrypoint.

    Parse command line options, set up logging, and process files specified on command line.

    :param argv: Optional command line arguments. `sys.argv` is used if argv is none.
    :return: None
    """
    args = parse_args(argv)
    init_logging(debug=args.debug)
    try:
        headers = {
            ACCOUNT_ID_HEADER: args.user_id,
            API_KEY_HEADER: args.api_key,
        }  # Authentication headers

        match args.command:
            case "scan":
                global ALLOW_LARGE
                ALLOW_LARGE = bool(getattr(args, "allow_large", False))
                process_files(
                    args.fasta, args.url, args.output_dir, headers, args.limit_rate
                )
            case "health":
                report_health(args.url, headers)
            case "usage":
                report_usage(args.url, headers)
            case (
                _
            ):  # Should never happen - unknown commands should abort during parsing
                logging.warning("Do not know how to execute command %s", args.command)

    except requests.exceptions.HTTPError as err:
        try:
            detail = err.response.json().get("detail", err.response.text[:300])
        except ValueError:
            detail = err.response.text[:300]
        logging.error(
            "Request failed with code %i (%s): %s",
            err.response.status_code,
            HTTPStatus(err.response.status_code).phrase,
            detail,
        )
        if err.response.status_code == 422 and "nucleotide" in str(detail):
            logging.error(
                "The screener accepts nucleotide sequences only. If this is a protein, back-translate it to a "
                "coding sequence (any standard codon table) and scan that."
            )
        return 1
    except (
        ValueError
    ) as err:  # payload cap and other input problems: say it plainly, no traceback
        logging.error("%s", err)
        return 1
    except Exception:  # pylint: disable=broad-exception-caught ; intentional catch-all wrapper
        logging.error(
            traceback.format_exc()
        )  # Write the traceback first so we end with the message.
        logging.error(
            "Unexpected exception encountered: please send a report to %s",
            CONTACT_EMAIL,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
