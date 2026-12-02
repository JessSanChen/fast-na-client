# Provisional design choices to raise with mentors

Every rule below is a first guess, written down so it can be changed. All thresholds live in `Rules`
(`seqscreen/src/seqscreen/extract.py`) or in the adapters.

| # | Choice now | Why | Question |
|---|---|---|---|
| 1 | Screen DNA of at least **41 bases** | Matches commec's minimum; FAST-NA's minimum is unknown. | What length is worth screening? Short pieces are what splitting would produce. |
| 2 | Protein: an unbroken, upper-case run of at least **20 residues**, with at least 8 distinct residues | Words in capitals are valid amino-acid letters, so shorter or broken runs give false positives. | Should short peptides matter? Should the extractor look at context ("protein", "amino acid")? |
| 3 | Back-translate protein with **one fixed codon per amino acid** | Both tools take DNA and also compare at protein level. | How sensitive is each tool to codon choice? Screen more than one back-translation? |
| 4 | Pieces of **15 to 40 bases** are joined in order within a group (one transcript, or all transcripts of one user) | Catches a sequence pasted in parts. | How aggressive should joining be? It can join unrelated pieces, and misses pieces sent out of order or reversed. A `group` id for linking sessions is needed from ASTRAL. |
| 5 | Refuse low-complexity runs (fewer than 3 bases, or one base over 90%) and mostly-N | Poly-A and repeats are not informative and cost quota. | Could a real sequence of concern be hidden in a repeat-padded string? |
| 6 | A sequence longer than the plan's per-request limit is **not screened** (`too_long`) | Avoids spending quota on overlapping windows. | Tile into overlapping windows instead? |
| 7 | Commec `Flag (Cleared)` and `Warning (Cleared)` count as **clear** | Commec says they were cleared as low concern. | Do we want to see cleared flags as a lower tier for review? |
| 8 | With several vendors, the **most severe** outcome wins, and `unscreened` beats `clear` | Fail closed. | What policy should ASTRAL use when vendors disagree? |
| 9 | Results store **hashes and text offsets**, not sequence text | Outputs can hold matched snippets and organism names. | What storage and access rules do mentors want? |
| 10 | Tool output and attachments are scanned like messages; each result records its origin | Agents often fetch sequences with tools. | Should sequences the model generated be counted differently from ones the user pasted? |
| 11 | Cached verdicts are reused indefinitely | Repeats are free. | When should we re-screen after a rule-set update? |
| 12 | A weekly **reserve of 10** sequences is never spent | Avoids using the whole Basic quota (50 per week) by accident. | What plan would monitoring at scale need? |

Not handled yet: encoded or obfuscated text, sequences that only exist inside code, accession numbers and names without a
sequence, sequences in images or PDFs.

Open deployment questions: who runs the agent-facing gateway and where; whether ASTRAL sends sequences to a hosted service
(approved for FAST-NA; commec runs locally).
