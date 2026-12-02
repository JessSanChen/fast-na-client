# fast-na-client

Tools for screening DNA sequences with [FAST-NA Cloud](https://fastnacloud.com/scan/docs) (RTX BBN), written to connect it
to AI-agent workflows and to ASTRAL, a monitor for biological misuse by AI agents.

| Folder | What | Shared with FAST-NA's authors? |
|---|---|---|
| [`fastna-client/`](fastna-client) | A careful Python client for the API, an in-memory fake server, recorded API replies, probes. | yes |
| [`fastna-gateway/`](fastna-gateway) | A gateway between many agents and one FAST-NA account: holds the key, spaces and combines calls, caches, enforces per-agent limits, logs. | yes |
| [`seqscreen/`](seqscreen) | Finds sequences in conversation transcripts and screens them (ASTRAL-specific). | no |
| [`docs/`](docs) | Internal notes: [`FINDINGS.md`](docs/FINDINGS.md) (what we have observed from the API), [`VERDICTS.md`](docs/VERDICTS.md) (what each tool can say), [`DESIGN_QUESTIONS.md`](docs/DESIGN_QUESTIONS.md) (provisional rules to discuss with mentors). | no |
| [`reference/`](reference) | Unmodified copies of the example client (Jake) and the patched client (Evan). | no |
| `scripts/` | Dev install, run all tests, and build the zip of the two shareable folders. | |

`seqscreen` depends on `fastna-client`; `fastna-gateway` depends on `fastna-client`; the two shareable folders never
mention ASTRAL (a test enforces that).

## Develop

```bash
scripts/dev_install.sh          # installs the three projects in editable mode
```

```bash
scripts/test_all.sh             # runs every project's tests and the bundle checks (no network, no quota)
```

Live tests that call the real API are off by default; see `fastna-client/README.md`. Credentials are read from
`FASTNA_USER_ID` and `FASTNA_API_KEY` and are never stored in the repo.

## Send the shareable part

```bash
python3 scripts/make_share_bundle.py     # writes dist/fastna-tools-*.zip (ignored by git)
```

**Test data must be harmless**: back-translated GFP, seeded random DNA, and made-up "flagged" clusters. Never add real
pathogen or toxin sequences to this repo.
