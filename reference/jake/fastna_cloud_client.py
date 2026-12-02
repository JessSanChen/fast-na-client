"""Client program to upload FASTA files to the FAST-NA Cloud REST server.

Input files are converted to JSON format, and submitted to the REST server for processing.
The tool then waits for results to be ready and downloads them.
"""
import argparse
import json
import logging
import os
import time
import traceback
from collections.abc import Sequence
from http import HTTPStatus
from pathlib import Path
from typing import Optional, Any

import requests
from Bio import SeqIO

ACCOUNT_ID_HEADER = 'x-account-id'
"""Request header field used for identifying the account making a request (case insensitive)."""

API_KEY_HEADER = 'x-api-key'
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

CONTACT_EMAIL = 'support@fastnascanner.com'
"""BBN contact email for support."""


def init_logging(debug=False):
    """Initialize the logging system.

    :param debug: Whether to enable debug level log messages.
    :return: None
    """
    msg_format = '%(asctime)s %(levelname)s %(message)s'
    date_format = '%m/%d/%Y %H:%M:%S'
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
    description = ('Client program to perform biosecurity scans on FASTA files using the FAST-NA® Cloud service. '
                   f'For more information visit https://fastnascanner.com or email {CONTACT_EMAIL}')
    arg_parser = argparse.ArgumentParser(description=description)
    subparsers = arg_parser.add_subparsers(dest='command')
    # Shared arguments
    shared = argparse.ArgumentParser(add_help=False)  # Doesn't need -h because it will be added by the subparsers
    shared.add_argument('-d', '--debug', action='store_true', help='Enable debug output')
    shared.add_argument('-u', '--url', default='https://fastnacloud.com/scan/', metavar='URL',
                        help='FAST-NA Cloud server URL (defaults to standard https://fastnacloud.com/scan/)')
    shared.add_argument('--user-id', default=os.environ.get('FASTNA_USER_ID'),
                        help='User identifier supplied by FAST-NA Cloud Shopify '
                             '(defaults to FASTNA_USER_ID environment variable)')
    shared.add_argument('--api-key', default=os.environ.get('FASTNA_API_KEY'),
                        help='API Key supplied by FAST-NA Cloud Shopify '
                             '(defaults to FASTNA_API_KEY environment variable)')
    # Health command
    subparsers.add_parser('health', parents=[shared], help='Check availability of FAST-NA Cloud service.')
    # Usage command
    subparsers.add_parser('usage', parents=[shared], help='Report service usage relative to limits on current plan.')
    # Scan command
    scan_args = subparsers.add_parser('scan', parents=[shared],
                                      help='Submit FASTA files for scanning and wait to retrieve responses.')
    scan_args.add_argument('fasta', nargs='+', help='FASTA files to upload', metavar='FASTA_FILE')
    scan_args.add_argument('-o', '--output-dir', metavar='DIR', help='Output directory', default='.')
    scan_args.add_argument('-l', '--limit-rate', action='store_true',
                           help='Limit submission rate to stay below limits (for scanning large numbers of files).')
    return arg_parser.parse_args(argv)


def make_request(fasta_path: os.PathLike[str]) -> list[dict[str, str]]:
    """Convert the contents of a FASTA file to a REST request.

    :param fasta_path: Path to a FASTA file.
    :return: A list of dicts, each representing a record in `fasta-path`.
    """
    result = []
    with open(fasta_path, encoding='utf8') as fp:
        for record in SeqIO.parse(fp, 'fasta'):
            result.append({'id': record.id,
                           'sequence': str(record.seq)})
    return result


def describe_usage(usage_info: dict[str, Any]) -> str:
    """Turn a service usage report into more human-friendly text.

    :param usage_info: usage report returned from FAST-NA Cloud
    :return: string summarizing usage information.
    """
    reports = []
    for category in ['bases', 'sequences', 'scans']:
        for metric in usage_info.get(category, []):
            used = f'{metric["used"]} of' if 'used' in metric else 'Up to'
            reset = f' (reset at {metric["reset_at"]})' if 'reset_at' in metric else ''
            reports.append(f'{used} {metric["limit"]} {metric["period"]} {category}{reset}')
    return ', '.join(reports)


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
    logger.info('Processing %s', fasta_path)
    data = make_request(fasta_path)
    response = requests.post(url, json=data, timeout=DEFAULT_TIMEOUT, headers=headers)
    response.raise_for_status()
    result = response.json()
    request_id = result['request_id']
    logger.info('Submitted %i sequences from %s as request %s', len(data), fasta_path, request_id)
    raw_usage: Optional[str] = response.headers.get('X-Service-Usage')
    if raw_usage:
        usage_info = json.loads(raw_usage)
        logger.info('Service usage on %s plan: %s', usage_info['plan'], describe_usage(usage_info))
    else:
        logger.info('No service usage information found in response')
    return request_id


def wait_for_requests(url: str, request_map: dict[str, Path], output_path: Path, headers: dict[str, str]) -> None:
    """Wait for a set of scan requests to be ready, then write scan results to output_path.

    :param url: The REST server URL.
    :param request_map: Dictionary mapping request IDs to source FASTA files.
    :param output_path: The output directory.
    :param headers: authentication information to include in the headers.
    """
    logger = logging.getLogger(__name__)
    wait_time = INITIAL_WAIT_TIME  # Start optimistic on wait time for results.
    while request_map:
        response = requests.get(url, timeout=DEFAULT_TIMEOUT, headers=headers)
        response.raise_for_status()
        ready_list = response.json()
        if not ready_list:
            logger.info('No requests are ready. Sleeping for %.1f seconds.', wait_time)
            time.sleep(wait_time)
            wait_time = min(wait_time * WAIT_TIME_BACKOFF, MAX_WAIT_TIME)  # Exponential backoff on wait time.
            continue
        wait_time = INITIAL_WAIT_TIME  # Once we get one result through, anticipate more coming quickly.
        for ready_request in ready_list:
            if ready_request not in request_map:
                logger.info('Removing stale request %s', ready_request)
                response = requests.delete(f'{url}/{ready_request}', timeout=DEFAULT_TIMEOUT, headers=headers)
                response.raise_for_status()
                continue
            response = requests.get(f'{url}/{ready_request}', timeout=DEFAULT_TIMEOUT, headers=headers)
            response.raise_for_status()
            result_path = output_path.joinpath(request_map[ready_request].with_suffix('.json').name)
            logger.info('Received response for %s, saving to %s', request_map[ready_request], result_path)
            with result_path.open('w', encoding='utf8') as fp:
                json.dump(response.json(), fp, indent=4)
            # delete this request from the expected set
            del request_map[ready_request]
            # delete from the server
            response = requests.delete(f'{url}/{ready_request}', timeout=DEFAULT_TIMEOUT, headers=headers)
            response.raise_for_status()


def process_files(fasta_files: Sequence[os.PathLike[str]], base_url: str,
                  output_dir: os.PathLike[str], headers: dict[str, str], limit_rate: bool) -> None:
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
    url = f'{base_url}/api/'
    request_map: dict[str, Path] = {}
    for index, fasta_file in enumerate(fasta_files):
        if limit_rate and index > 0:  # Wait between submissions to avoid hitting limits on large batches.
            time.sleep(RATE_LIMIT_DELAY)
        request_id = post_file(fasta_file, url, headers)
        request_map[request_id] = Path(fasta_file)
    # Now poll for results and write them to the output directory
    wait_for_requests(url, request_map, Path(output_dir), headers)


def report_health(url: str, headers: dict[str, str]) -> None:
    """Poll the FAST-NA Cloud health endpoint and report the results.

    :param url: The REST server URL.
    :param headers: authentication information to include in the headers.
    """
    logging.info('Requesting health report from %s', url)
    response = requests.get(f'{url}/health', timeout=DEFAULT_TIMEOUT, headers=headers)
    response.raise_for_status()
    report = response.json()
    logging.info('Report at %s: status: %s, database: %s', report['timestamp'], report['status'], report['database'])


def report_usage(url: str, headers: dict[str, str]) -> None:
    """Poll the FAST-NA Cloud usage endpoint and report the results.

    :param url: The REST server URL.
    :param headers: authentication information to include in the headers.
    """
    logging.info('Requesting usage report from %s', url)
    response = requests.get(f'{url}/api/usage', timeout=DEFAULT_TIMEOUT, headers=headers)
    response.raise_for_status()
    usage_info = response.json()
    logging.info('Service usage on %s plan: %s', usage_info['plan'], describe_usage(usage_info))


def main(argv: Optional[Sequence[str]] = None):
    """Command line entrypoint.

    Parse command line options, set up logging, and process files specified on command line.

    :param argv: Optional command line arguments. `sys.argv` is used if argv is none.
    :return: None
    """
    args = parse_args(argv)
    init_logging(debug=args.debug)
    try:
        headers = {ACCOUNT_ID_HEADER: args.user_id, API_KEY_HEADER: args.api_key}  # Authentication headers

        match args.command:
            case 'scan':
                process_files(args.fasta, args.url, args.output_dir, headers, args.limit_rate)
            case 'health':
                report_health(args.url, headers)
            case 'usage':
                report_usage(args.url, headers)
            case _:  # Should never happen - unknown commands should abort during parsing
                logging.warning('Do not know how to execute command %s', args.command)

    except requests.exceptions.HTTPError as err:
        logging.error('Request failed with code %i (%s): %s', err.response.status_code,
                      HTTPStatus(err.response.status_code).phrase, err.response.json()['detail'])
    except Exception:  # pylint: disable=broad-exception-caught ; intentional catch-all wrapper
        logging.error(traceback.format_exc())  # Write the traceback first so we end with the message.
        logging.error('Unexpected exception encountered: please send a report to %s', CONTACT_EMAIL)


if __name__ == '__main__':
    main()
