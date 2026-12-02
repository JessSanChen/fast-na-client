# fast-na-client

A careful Python client for the [FAST-NA Cloud](https://fastnacloud.com/scan/docs) screening API, with an in-memory fake
server so it can be tested without spending quota. Part of work toward screening sequences found in AI agent
transcripts (ASTRAL). Findings about the real API are in [`docs/FINDINGS.md`](docs/FINDINGS.md).

```bash
pip install -e ".[dev]"
```

```bash
python -m pytest            # offline: unit tests against the fake server (free, about a second)
```

```bash
FASTNA_USER_ID=... FASTNA_API_KEY=... FASTNA_LIVE=1 python -m pytest tests/live   # real API, costs 1 sequence
```

```bash
fastna-cloud scan testdata/harmless_valid.fasta --archive-dir runs/out
```

Credentials are read from `FASTNA_USER_ID` and `FASTNA_API_KEY` and are never written to files or logs.
**Test data must be harmless**: `testdata/` holds back-translated GFP and seeded random DNA, and the fake server uses a
made-up "flagged" cluster. Never add real pathogen or toxin sequences to this repo.

## Layout

| Path | What |
|---|---|
| `src/fastna_client/` | the FAST-NA client: `transport` (rate limit, retries), `client`, `models` (tolerant parsing), `fasta`, `cli` |
| `src/seqscreen/` | finds sequences in transcripts (`extract`), maps vendor verdicts to one vocabulary (`verdicts`), plans and runs screening with dedupe, cache and budget (`orchestrator`), vendor `adapters/` |
| `examples/` | synthetic sample transcripts with known harmless sequences, and the script that generates them |
| `tests/unit/`, `tests/fakes/` | offline tests and the fake server (with injectable faults) |
| `tests/live/` | opt-in tests against the real API, with a quota reserve |
| `probes/` | one-off experiments that record raw API behaviour |
| `docs/` | `FINDINGS.md` (observed API behaviour), `VERDICTS.md` (what each tool can say), `DESIGN_QUESTIONS.md` (provisional rules to discuss with mentors), dated API snapshots |
| `reference/` | unmodified copies of the example client (Jake) and the patched client (Evan) |

## Screening a transcript file

```bash
seqscreen extract examples/sample_transcripts.json            # list what would be screened (no API calls)
```

```bash
seqscreen run examples/sample_transcripts.json --dry-run      # plan the requests and quota use, send nothing
```

```bash
seqscreen run examples/sample_transcripts.json --max-new 6 --cache runs/cache.jsonl --out runs/results.jsonl
```
