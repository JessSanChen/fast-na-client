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
| `src/fastna_client/` | the client: `transport` (rate limit, retries), `client`, `models` (tolerant parsing), `fasta`, `cli` |
| `tests/unit/`, `tests/fakes/` | offline tests and the fake server (with injectable faults) |
| `tests/live/` | opt-in tests against the real API, with a quota reserve |
| `probes/` | one-off experiments that record raw API behaviour |
| `docs/` | `FINDINGS.md` (what we have observed) and dated snapshots of API replies |
| `reference/` | unmodified copies of the example client (Jake) and the patched client (Evan) |
