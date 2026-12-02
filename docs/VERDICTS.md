# What the screening tools can say about one sequence

Executable version: `seqscreen/src/seqscreen/verdicts.py` (tested in `seqscreen/tests/unit/test_verdicts.py`).
FAST-NA rows are **observed** unless marked; commec rows are read from the v2.1.0 source (`commec/config/result.py`) and have
**not been run** by us yet.

Neither tool says "safe". `clear` means nothing in that tool's reference sets matched. Commec says so itself: no hits means
"sequence risk is unknown, possibly generated in silico". `flagged` means "needs human biosecurity review", not "dangerous".

## Our four outcomes

| Outcome | Meaning |
|---|---|
| `clear` | Screened; nothing matched. |
| `warning` | Screened; low-confidence concern (commec only). |
| `flagged` | Screened; matched a sequence of concern. |
| `unscreened` | No real verdict. Always has a reason. Never treated as clear. |

Reasons: `too_short`, `too_long`, `invalid_input`, `unsupported`, `quota`, `timeout`, `vendor_error`, `incomplete`,
`partial_screen`, `skipped`, `unknown` (any status we do not recognise).

## FAST-NA Cloud

Per sequence (`results.query_summaries[].status`):

| FAST-NA says | Meaning | Our outcome |
|---|---|---|
| `no match` | No region matched a controlled cluster. | `clear` |
| `match` | At least one region matched. Lists each region: cluster (group of controlled taxa, with description and NCBI taxon ids), query start and end (1-based, inclusive, forward DNA coordinates), and the matching reference (accession, DNA or AA, forward or reverse complement, k-mer or pattern rule). | `flagged` |
| `error` | The server could not screen this sequence (`error_message` says why). | `unscreened` / `vendor_error` |

There is no score and no warning tier. Not yet known: whether very short sequences are screened, and what the cluster field
`optional` means (documented only as "True indicates that this cluster is optional").

Around the verdict:

| Where | Value | Meaning |
|---|---|---|
| Submit reply | `uploaded` | Accepted. |
| Poll reply | HTTP 202, `still processing file` | Running (not in the documented list). |
| Poll reply | `complete` with `results` | Done. |
| Poll reply | `incomplete`, `not found` | Documented, never seen. Meaning unknown. |
| `results.status` | `completed` / `error` | Whole run finished or failed. |
| HTTP 422 | invalid letters | The **whole request** is rejected, nothing is screened, no quota used. |
| HTTP 429 | frequency, quota, or too many pending requests | Retry later. |

## commec (IBBIS Common Mechanism)

Runs locally. Three steps: biorisk search (HMM profiles), taxonomy search (protein BLASTX, then nucleotide BLASTN against
regulated organisms), then a low-concern search that can clear earlier flags. A query's final status is the most severe
status of its steps.

| commec says | Meaning | Our outcome |
|---|---|---|
| `Pass` | Not flagged by any step. | `clear` |
| `Warning (Cleared)` | Warning cleared: low-concern region (for example a housekeeping gene). | `clear` (detail kept) |
| `Flag (Cleared)` | Flag cleared: low-concern region (for example a common synbio part). | `clear` (detail kept) |
| `Warning` | Possible concern, low confidence (for example a virulence factor shared with non-regulated organisms). | `warning` |
| `Flag` | Contains a sequence of concern; needs further review. | `flagged` |
| `Pass (Skipped Taxonomy)` | Not flagged, but taxonomy steps were switched off. | `unscreened` / `partial_screen` |
| `Skip (too short)` | Under 41 bases. | `unscreened` / `too_short` |
| `Skip (too long)` | Over 100,000 bases. | `unscreened` / `too_long` |
| `Skip` | A step was skipped on purpose. | `unscreened` / `skipped` |
| `Incomplete` | Screening did not run to completion. | `unscreened` / `incomplete` |
| `Error` | A step failed. | `unscreened` / `vendor_error` |
| `-` | Status never set. | `unscreened` / `unknown` |

Which organisms count as regulated depends on the control lists and the `--regions` option (for example EU, US, BR).
