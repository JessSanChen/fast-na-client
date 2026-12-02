# fastna-client

A small Python client for the FAST-NA Cloud REST API, with an in-memory fake server and a test suite.
We wrote it while connecting FAST-NA to workflows where many callers share one account, and we are sharing it
for review. Corrections and suggestions are very welcome.

Requires Python 3.11 or newer. The only runtime dependency is `httpx`.

```bash
pip install -e ".[dev]"
```

## Use

```python
from fastna_client import FastNAClient, QuerySequence

with FastNAClient() as client:  # reads FASTNA_USER_ID and FASTNA_API_KEY from the environment
    result = client.scan([QuerySequence("seq1", "ATGACCGGTCTAAGCTTGCAGGATCC")])
    print(result.flagged)  # True if any sequence matched
    print(result.all_screened)  # True only if every sequence got a real verdict
```

Command line (same environment variables):

```bash
fastna-cloud health
fastna-cloud usage
fastna-cloud scan my_sequences.fasta --archive-dir results
```

`scan` exits 0 if everything was screened and clear, 10 if anything matched, 11 if something could not be screened,
and 1 on any error. Credentials are never written to files or logs, and never appear in error messages.

## What it does

- **Touches only its own requests.** It reads and deletes only request ids it submitted, and has no method for the
  account-wide `GET /api/` list.
- **Spaces calls** by the documented 5 seconds (configurable with `min_interval`).
- **Retries carefully.** `GET` and `DELETE` are retried on 429 and 5xx, honouring `Retry-After`. A submit (`POST`) is
  retried only when the server clearly did not take it (429, 503, or a connection that never opened). After any other
  failure it raises `SubmissionStateUnknown`, because a blind retry could submit twice and spend quota twice.
- **Reads replies tolerantly.** Unknown fields and unexpected shapes never crash a scan. `ScanResult.raw` always keeps
  the original reply. The usage report is read in both the list shape and the dict shape.
- **Does not mistake an error for a clean result.** A sequence the server could not screen is reported as such, and
  `all_screened` is false.
- **Saves before it deletes.** With `archive_dir`, the raw reply is written to disk before the server copy is deleted.
  If the write fails, the server copy is kept.

## Differences from the example client, and why

The example client is a good starting point and works well for one user on one account. These changes address shared
accounts and transient failures:

- It polls each of its own request ids instead of reading the list of all ready results, and it never deletes results it
  did not submit. On a shared account, the list contains other callers' results.
- It retries on 429 and 5xx (with the submit rule above) instead of stopping at the first error.
- It reads the usage report in either shape (see below).

Evan Seeyave's patched client was a helpful reference for the shared-account behaviour.

## Behaviour we observed (2026-12-02, Basic plan)

These came from our own runs with harmless test sequences. The raw replies are in `docs/api-snapshots/`.

| Observation | Detail |
|---|---|
| In progress | `GET /api/{id}` returns HTTP 202 with `"status": "still processing file"`. This status is not in the documented list. |
| Finished | `"status": "complete"` at the top level and `"completed"` inside `results`. |
| Submit reply | `201` with `request_id` and `"status": "uploaded"`. A 300-base sequence finished 2 to 3 seconds later. |
| Usage report | `/api/usage` and the `X-Service-Usage` header both use dicts keyed by period (for example `sequences.weekly`). The header also reports `bases.per-request.used`. |
| Bad input | HTTP 422 rejects the whole request and names the sequence ids and letters. It did not count against the weekly quota. |
| Unknown or deleted id | `404` with `{"detail": "Request could not be found: <id>"}`. |
| Swagger | `openapi.json` has no `servers` entry, so "Try it out" calls `/health` instead of `/scan/health`. |
| Not reproduced | Transient 404s and stuck scans, polling every 0.5 s on 3 single-sequence requests. They may need concurrent load. |

## Tests

```bash
python -m pytest
```

Offline tests run against an in-memory fake of the API (virtual time, no network, about a second). The fake ships
in the package as `fastna_client.testing` so code built on the client (such as the gateway) can use it too. It can inject
the failures we have heard about: transient 404s, stuck scans, 429 with `Retry-After`, 5xx, and each usage shape.
`tests/unit/test_contract.py` validates the fake's replies and the recorded real replies against the schemas in
the OpenAPI file recorded on 2026-12-02 (`src/fastna_client/testing/data/`), so the fake cannot drift from the
documented format.

Live tests call the real API, so they are off unless you opt in. They cost **one** sequence of weekly quota, and skip
themselves if fewer than 10 sequences would remain:

```bash
FASTNA_USER_ID=... FASTNA_API_KEY=... FASTNA_LIVE=1 python -m pytest tests/live
```

`probes/` has two small scripts that record raw replies (`status_probe.py`, `early_poll_probe.py`) if you would like to
reproduce what is in the table above. Each submits 1 to 3 sequences.

## Test data

All test sequences are harmless: back-translated GFP, or seeded random bases (`testdata/`). The fake server reports
"matches" using a made-up cluster. Please do not add real pathogen or toxin sequences to this repository.

## Layout

| Path | What |
|---|---|
| `src/fastna_client/` | `client`, `transport` (spacing and retries), `models` (tolerant parsing), `errors`, `fasta`, `cli` |
| `src/fastna_client/testing/` | the in-memory fake server, schema validators and the recorded OpenAPI file |
| `tests/` | `unit/`, `live/`, `fixtures/` |
| `docs/api-snapshots/` | recorded replies, dated |
| `probes/`, `testdata/` | experiments and harmless inputs |

## Related

The shared gateway built on this client is the sibling folder `fastna-gateway`. No licence has been chosen yet.
