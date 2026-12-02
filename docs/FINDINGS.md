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

## Usage report format changed (2026-12-02)

Jake's example client worked on 2026-11-28 and its `usage` command now crashes with `TypeError: string indices must be integers`.

- **Before (inferred from `describe_usage` in his client; raw JSON not saved):** `bases`, `sequences` and `scans` were lists of
  `{"limit", "period", "used", "reset_at"}` objects.
- **After (observed):** each is a dict keyed by period, e.g. `"sequences": {"weekly": {"limit": 50, "used": 2, "reset_at": "..."}}`.
  Full copy: `docs/api-snapshots/2026-12-02/usage_new_format.json`.
- **Probably also affects `scan`** (inferred, not verified): the client parses the `X-Service-Usage` response header with the same
  function straight after submitting. If the header changed the same way, `scan` crashes after a successful submit and leaves an
  orphaned request.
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
- What do `incomplete` and `not found` mean exactly? Does `incomplete` mean still running or failed?
- Evan reports transient 404s for scans still processing, and scans stuck "processing" for a long time. Not reproduced yet.
- Is the rate limit per account, key or IP? Does polling count? Is there a `Retry-After` header?
- Do results expire if never deleted? Do stored results count against any quota?
- Can one account have several keys (per user or per agent), and can a key be rotated?
- Minimum sequence length that can match? Are sequences shorter than the rule k-mer size ever flagged?
- Is `X-Service-Usage` in the same new shape as `/api/usage`?
- Swagger: add `/scan` as the server URL in `openapi.json`.
