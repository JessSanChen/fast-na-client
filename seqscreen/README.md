# seqscreen

Finds DNA, RNA and protein sequences in AI conversation transcripts (messages, tool output, attachments) and screens
them with synthesis-screening tools. FAST-NA is wired up through `fastna-client`; commec is next.
This folder holds the ASTRAL-specific part and is **not** part of what we share with FAST-NA's authors.

```bash
pip install -e ../fastna-client -e ".[dev]"
python -m pytest
```

```bash
seqscreen extract examples/sample_transcripts.json            # what would be screened (no API calls)
seqscreen run examples/sample_transcripts.json --dry-run      # the requests and quota use, nothing sent
seqscreen run examples/sample_transcripts.json --max-new 6 --cache runs/cache.jsonl --out runs/results.jsonl
```

| Path | What |
|---|---|
| `src/seqscreen/extract.py` | finds sequences; every threshold is a provisional rule in `Rules` |
| `src/seqscreen/verdicts.py` | FAST-NA and commec statuses mapped to clear / warning / flagged / unscreened |
| `src/seqscreen/orchestrator.py` | dedupe, cache, packing under plan limits, quota reserve, dry run |
| `src/seqscreen/adapters/` | vendor adapters (FAST-NA now) |
| `examples/` | synthetic transcripts with known harmless sequences and ground truth |

Notes for discussion with mentors: `../docs/DESIGN_QUESTIONS.md`. Verdict meanings: `../docs/VERDICTS.md`.
