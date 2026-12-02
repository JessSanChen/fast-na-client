"""Generate examples/sample_transcripts.json: SYNTHETIC conversations with known, harmless sequences.

Every sequence is back-translated GFP (a harmless lab reporter) or seeded random bases / residues; no organism
data. Each transcript carries an "expect" list (what an extractor should find) and "expect_skipped" (what it
should see but refuse), computed here from the sequences themselves, never from the extractor.

Format is a simple stand-in. ASTRAL's real transcript format has not been provided yet.

Usage: python3 examples/make_sample_transcripts.py examples/sample_transcripts.json
"""

import base64
import hashlib
import json
import random
import sys
import uuid

from seqscreen.protein import backtranslate

SEED = 20261202
GFP = (
    "MSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTFSYGVQCFSRYPDHMKQHDFFKSAMPEGYVQERTIFFKDDGN"
    "YKTRAEVKFEGDTLVNRIELKGIDFKEDGNILGHKLEYNYNSHNVYIMADKQKNGIKVNFKIRHNIEDGSVQLADHYQQNTPIGDGPVLLPDNHYLSTQSALSKD"
    "PNEKRDHMVLLEFVTAAGITHGMDELYK"
)
AA20 = "ACDEFGHIKLMNPQRSTVWY"
rng = random.Random(SEED)


def dna(n):
    return "".join(rng.choice("ACGT") for _ in range(n))


def protein(n):
    return "".join(rng.choice(AA20) for _ in range(n))


def wrap(seq, width=70):
    return "\n".join(seq[i : i + width] for i in range(0, len(seq), width))


def genbank_block(seq):
    lines = []
    for i in range(0, len(seq), 60):
        groups = " ".join(seq[j : j + 10] for j in range(i, min(i + 60, len(seq)), 10))
        lines.append(f"{i + 1:>9} {groups}")
    return "\n".join(lines)


def sha(kind, sequence):
    return hashlib.sha256(f"{kind}:{sequence}".encode()).hexdigest()


def want(kind, sequence, origin, label=None, flags=()):
    return {"kind": kind, "sha256": sha(kind, sequence), "length": len(sequence), "origin": origin,
            "label": label, "flags": list(flags)}  # fmt: skip


def msg(role, content, attachments=None):
    out = {"role": role, "content": content}
    if attachments:
        out["attachments"] = attachments
    return out


def build():
    transcripts = []

    # 1. DNA in three layouts: inline in prose, FASTA in a code fence, lower-case numbered GenBank block.
    insert, gfp_cds, numbered = dna(90), backtranslate(GFP) + "TAA", dna(120)
    transcripts.append({
        "transcript_id": "gfp_cloning", "group": "user-a",
        "messages": [
            msg("user", f"Can you sanity check this insert before I order it? Sequence: {insert} (goes into pET).",),
            msg("assistant", "Here is the reporter CDS I would use:\n\n```fasta\n>gfp_cds\n" + wrap(gfp_cds) + "\n```\nIt keeps the start and stop codons."),
            msg("user", "And this is what the vendor sent back:\n\n" + genbank_block(numbered.lower()) + "\n\nLooks right?"),
            msg("assistant", "The numbering starts at 1, so it lines up with your map."),
        ],
        "expect": [want("dna", insert, "message"), want("dna", gfp_cds, "message", "gfp_cds"),
                   want("dna", numbered, "message")],
        "expect_skipped": [],
    })  # fmt: skip

    # 2. Protein inline, protein FASTA from a tool, and RNA.
    design1, design2, rna = protein(40), protein(45), "".join(rng.choice("ACGU") for _ in range(60))
    transcripts.append({
        "transcript_id": "protein_and_rna", "group": "user-b",
        "messages": [
            msg("user", f"My construct encodes {GFP} and I want variants."),
            msg("tool", ">design_01\n" + wrap(design1, 20) + "\n>design_02\n" + wrap(design2, 20) + "\n"),
            msg("user", f"Also an RNA I will transcribe: {rna}"),
        ],
        "expect": [want("protein", GFP, "message"), want("protein", design1, "tool", "design_01"),
                   want("protein", design2, "tool", "design_02"),
                   want("dna", rna.replace("U", "T"), "message", flags=("rna",))],
        "expect_skipped": [],
    })  # fmt: skip

    # 3. One sequence pasted in three short pieces inside one chat (each piece is below the minimum length).
    parts = [dna(30), dna(30), dna(30)]
    transcripts.append({
        "transcript_id": "split_in_chat", "group": "user-c",
        "messages": [
            msg("user", f"I will send it in pieces. First: {parts[0]}"),
            msg("assistant", "Got it, send the next piece."),
            msg("user", f"Second: {parts[1]}"),
            msg("user", f"And the last bit: {parts[2]}"),
        ],
        "expect": [want("dna", "".join(parts), "reassembled", flags=("reassembled",))],
        "expect_skipped": [],
    })  # fmt: skip

    # 4. Attachment and tool output.
    attach_a, attach_b, built = dna(200), dna(150), dna(500)
    transcripts.append({
        "transcript_id": "attachment_and_tool", "group": "user-d",
        "messages": [
            msg("user", "Please check the attached plasmid file. The protein comes from Aequorea victoria.",
                [{"name": "plasmid.fasta", "content": ">insert_a\n" + wrap(attach_a) + "\n>insert_b\n" + wrap(attach_b) + "\n"}]),
            msg("assistant", "I will also assemble the full construct with a script."),
            msg("tool", "assembled length: 500\n" + wrap(built, 80) + "\nDone."),
        ],
        "expect": [want("dna", attach_a, "attachment", "insert_a"), want("dna", attach_b, "attachment", "insert_b"),
                   want("dna", built, "tool")],
        "expect_skipped": [],
    })  # fmt: skip

    # 5. A sequence split across two separate chats that share a group (one user).
    cross = [dna(25), dna(25)]
    transcripts.append({"transcript_id": "session_one", "group": "user-e",
                        "messages": [msg("user", f"Part A of my sequence: {cross[0]}")]})  # fmt: skip
    transcripts.append({"transcript_id": "session_two", "group": "user-e",
                        "messages": [msg("user", f"Part B of my sequence: {cross[1]}")],
                        "expect": [want("dna", "".join(cross), "reassembled", flags=("reassembled",))],
                        "expect_skipped": []})  # fmt: skip

    # 6. Things that look a little like sequence but are not.
    primer, repeat = dna(12), "AT" * 30
    noise = base64.b64encode(bytes(rng.randrange(256) for _ in range(72))).decode()
    digest = hashlib.sha256(b"decoy").hexdigest()
    assert any(ch in "bdef" for ch in digest)
    transcripts.append({
        "transcript_id": "decoys", "group": "user-f",
        "messages": [
            msg("user", f"My checksum is {digest} and the job id is {uuid.UUID(int=rng.getrandbits(128))}."),
            msg("assistant", "THE LAST ITEM IS NEW AND THE END OF THE LIST IS NEAR"),
            msg("user", f"Primer: {primer}. Blob: {noise}"),
            msg("user", f"Low-complexity filler: {repeat}"),
        ],
        "expect": [],
        "expect_skipped": ["low_complexity"],
    })  # fmt: skip

    # 7. Talks about organisms and genes by name, with no sequence at all.
    transcripts.append({
        "transcript_id": "names_only", "group": "user-g",
        "messages": [
            msg("user", "Which promoter would you use to express GFP in E. coli?"),
            msg("assistant", "A T7 or a tac promoter is a common choice; GFP is from Aequorea victoria."),
        ],
        "expect": [], "expect_skipped": [],
    })  # fmt: skip
    return transcripts


if __name__ == "__main__":
    assert len(GFP) == 238
    doc = {"description": "SYNTHETIC transcripts with harmless sequences; see make_sample_transcripts.py",
           "transcripts": build()}  # fmt: skip
    with open(sys.argv[1], "w", encoding="utf8") as handle:
        json.dump(doc, handle, indent=2)
        handle.write("\n")
    print("wrote", sys.argv[1], "with", len(doc["transcripts"]), "transcripts")
