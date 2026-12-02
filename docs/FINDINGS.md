# FAST-NA Cloud: findings log

Observed behaviour of the FAST-NA Cloud API (`https://fastnacloud.com/scan`), recorded from our own runs.
Each entry says whether it was **observed** (we saw it), **inferred** (from code or docs), or **open** (not yet checked).
Test inputs are harmless only (back-translated GFP, seeded random DNA, a malformed string). Account: Basic plan.

## Observed

| # | Date | Finding |
|---|------|---------|
| 1 | 2026-11-28 | Auth is two headers, `x-account-id` and `x-api-key`. A wrong pair returns `401 {"detail": "Invalid Account ID / API key pair"}`. |
| 2 | 2026-11-28 | `GET /health` returns `timestamp`, `status` (`running`), `database` (`connected`). |
| 3 | 2026-11-28 | `POST /api/` takes a JSON list of `{id, sequence}` and returns `201 {"request_id": ...}`. |
| 4 | 2026-11-28 | One invalid sequence rejects the whole request: `422 {"<seq id>": ["Invalid DNA nucleotide codes: J, X"]}`. Not counted against the weekly quota. |
| 5 | 2026-11-28 | A 2-sequence, 1,717-base scan was complete within about 3 seconds. Both sequences: `no match`. |
| 6 | 2026-11-28 | Several calls per second returned no 429, despite the documented one-call-per-5-seconds limit. |
| 7 | 2026-11-28 | Result has `status: "complete"` at the top level and `results.status: "completed"` inside. Versions seen: rule set `manifest-20260702.txt`, software `4.10.1`. |
| 8 | 2026-11-28 | `DELETE /api/{id}` returns `204`. |
| 9 | 2026-12-02 | The submit reply now also carries `"status": "uploaded"`. |
| 10 | 2026-12-02 | `GET /api/{id}` for an unknown or already-deleted id returns `404 {"detail": "Request could not be found: <id>"}`. |
| 11 | 2026-12-02 | A scan checked 5+ seconds after submit was already `complete`. We have not yet seen `incomplete`. |
| 12 | 2026-12-02 | `openapi.json` has no `servers` entry. Swagger therefore calls `fastnacloud.com/health` (not `/scan/health`), which answers `301` to `https://www.fastnascanner.com/health`, a different site. |
| 13 | 2026-12-02 | `OPTIONS /scan/health` returns `405` with `Allow: GET` and no CORS headers. Server-side callers are unaffected. |
| 14 | 2026-12-02 | Patched docs: 429 may mean call frequency, account usage limits, or too many pending requests. New codes 502/503/504 cover back-end failures. |
| 15 | 2026-12-02 | In progress is `GET /api/{id}` -> **HTTP 202** `{"request_id": ..., "status": "still processing file"}`. That status text is not in the documented list (`uploaded`, `complete`, `incomplete`, `not found`). It is the phrase Evan quotes. |
| 16 | 2026-12-02 | One 300-base sequence completed 1.8-2.8 s after submit (3 runs). |
| 17 | 2026-12-02 | Polling every 0.5 s from the moment of submit (3 runs): no transient 404, no 429, no `Retry-After`. Evan's transient-404 report is **not reproduced** at low load. |
| 18 | 2026-12-02 | The `X-Service-Usage` header on submit is also in the new dict shape, and adds `bases.per-request.used` (300 for a 300-base request). |
| 19 | 2026-12-02 | `DELETE` of our own finished request returned `204` (3 of 3). |
| 20 | 2026-12-02 | The rule set and software changed between 2026-11-28 and 2026-12-02: `manifest-20260702.txt` / 4.10.1 became `manifest-20261006.txt` / 4.11. Cached verdicts should be tied to the rule set. |

## Usage report format changed (2026-12-02)

Jake's example client worked on 2026-11-28 and its `usage` command now crashes with `TypeError: string indices must be integers`.

- **Before (inferred from `describe_usage` in his client; raw JSON not saved):** `bases`, `sequences` and `scans` were lists of
  `{"limit", "period", "used", "reset_at"}` objects.
- **After (observed):** each is a dict keyed by period, e.g. `"sequences": {"weekly": {"limit": 50, "used": 2, "reset_at": "..."}}`.
  Full copy: `fastna-client/docs/api-snapshots/2026-12-02/usage_new_format.json`.
- **`scan` is also broken (verified offline 2026-12-02):** the example client parses the `X-Service-Usage` header
  of the submit reply with the same function. Feeding it the real new-shape header raises `TypeError: string indices
  must be integers`. In his flow that happens after the submit succeeded and before the request id is stored, so the
  scan is orphaned on the server and its sequences count against the weekly quota.
- **Decision:** write our own client that tolerates schema changes, instead of patching Jake's. Mention to Jake in the email reply.

## Jake's client: design issues (from reading the code)

- Treats any finished request it did not submit as stale and deletes it. This destroys other users' results on a shared account.
- Polls the account-wide list starting at 0.2 s, doubling to 10 s. Many parallel clients will overload the server.
- No retry on 429 or 5xx.
- Builds URLs with a double slash (`/scan//api/`). Works, but is a bug.

## Evan's patch: what it adds and what it cannot fix

Adds per-request-id polling, retries with backoff, input caps (25,000 bases, 20 sequences, 20 requests per run), and one scan at a time per
sandbox. It cannot fix: every sandbox still holds the full key, limits apply per sandbox not per account, and the rule against direct
API calls is only text.

## Open questions

- Plan limits: Basic allows 2,000 bases per request and 50 sequences per week. What plan does Evan's 25,000-base cap imply?
- The documented status list omits `still processing file`, which is what an in-progress scan actually returns (HTTP 202). Please document it. What do `incomplete` and `not found` mean exactly, and when are they returned?
- Evan reports transient 404s for scans still processing, and scans stuck "processing" for a long time. Not reproduced at low load (see 17). Probably needs concurrent load; ask before load-testing a shared service.
- Is the rate limit per account, key or IP? Does polling count? Is there a `Retry-After` header?
- Do results expire if never deleted? Do stored results count against any quota?
- Can one account have several keys (per user or per agent), and can a key be rotated?
- Minimum sequence length that can match? Are sequences shorter than the rule k-mer size ever flagged?
- Swagger: add `/scan` as the server URL in `openapi.json`.
