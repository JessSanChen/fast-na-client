"""The extractor against ground truth that was written down before the extractor was run."""

import json
import re

import pytest

from seqscreen import Rules, extract_transcripts, load_transcripts
from seqscreen.transcripts import Message, Transcript
from tests.conftest import REPO

SAMPLE = REPO / "examples" / "sample_transcripts.json"


def one(text: str, role: str = "user") -> list[Transcript]:
    return [Transcript("t", "g", (Message(role, text),))]


def found(text: str, rules: Rules | None = None):
    return extract_transcripts(one(text), rules)


def key(c):
    return (c.kind, c.sha256, c.origin, c.label, tuple(c.flags))


def test_finds_exactly_the_expected_sequences_in_the_sample():
    expected = {
        (e["kind"], e["sha256"], e["origin"], e["label"], tuple(e["flags"]))
        for t in json.loads(SAMPLE.read_text())["transcripts"]
        for e in t.get("expect", [])
    }
    got = {key(c) for c in extract_transcripts(load_transcripts(SAMPLE)).candidates}
    assert got == expected  # nothing missed, nothing extra


def test_sample_decoys_are_seen_and_refused_not_silently_dropped():
    reasons = {s.reason for s in extract_transcripts(load_transcripts(SAMPLE)).skipped}
    assert reasons == {"low_complexity"}


def test_spans_point_back_to_the_original_text():
    transcripts = load_transcripts(SAMPLE)
    by_id = {t.transcript_id: t for t in transcripts}
    for c in extract_transcripts(transcripts).candidates:
        pieces = []
        for span in c.spans:
            message = by_id[span.transcript_id].messages[span.message_index]
            text = message.content
            if span.source.startswith("attachment:"):
                text = next(a.content for a in message.attachments if a.name == span.source[11:])
            pieces.append(text[span.start : span.end])
        letters = re.sub(r"[^A-Za-z]", "", "".join(pieces)).upper().replace("U", "T")
        assert letters == c.sequence, c.candidate_id


def test_cross_session_joining_can_be_scoped_to_one_transcript():
    rules = Rules(reassemble_scope="transcript")
    result = extract_transcripts(load_transcripts(SAMPLE), rules)
    origins = [c.candidate_id for c in result.candidates if c.origin == "reassembled"]
    assert origins == ["split_in_chat#reassembled"]
    assert sum(s.reason == "fragment_too_short" for s in result.skipped) == 2


def test_reassembly_can_be_switched_off():
    result = extract_transcripts(load_transcripts(SAMPLE), Rules(reassemble=False))
    assert not [c for c in result.candidates if c.origin == "reassembled"]


# -- boundaries and look-alikes -------------------------------------------------------------------------

DNA_41 = "ATGCGTACCGATTGCAGGCTAATCGGATCCTAGGCTAACGT"


def test_length_boundary_for_dna():
    assert len(DNA_41) == 41
    assert len(found(f"seq: {DNA_41}").candidates) == 1
    short = found(f"seq: {DNA_41[:-1]}")
    assert not short.candidates and short.skipped[0].reason == "fragment_too_short"


def test_ordinary_text_hashes_and_ids_are_not_sequences():
    text = "Ship it. sha256 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08 uuid 123e4567-e89b-12d3-a456-426614174000"
    assert not found(text).candidates


def test_capitalised_heading_is_not_a_protein_but_an_unbroken_upper_case_run_is():
    assert not found("THE LAST ITEM IS NEW AND THE END OF THE LIST IS NEAR").candidates
    protein = "MSKGEELFTGVVPILVELDGDVNGHKF"
    assert [c.kind for c in found(f"protein {protein}").candidates] == ["protein"]


def test_lower_case_protein_in_prose_is_ignored():
    assert not found("mskgeelftgvvpilveldgdvnghkfsvsgegegdatygkl").candidates


def test_dna_is_not_double_counted_as_protein():
    result = found(f"seq: {DNA_41}")
    assert [c.kind for c in result.candidates] == ["dna"] and not result.skipped


def test_rna_is_converted_and_ambiguity_codes_are_flagged():
    rna = DNA_41.replace("T", "U")
    assert found(rna).candidates[0].sequence == DNA_41
    assert "rna" in found(rna).candidates[0].flags
    ambiguous = DNA_41[:20] + "R" + DNA_41[21:]
    assert "iupac_ambiguity" in found(ambiguous).candidates[0].flags


def test_mostly_n_is_refused():
    assert found("N" * 60).skipped[0].reason == "mostly_n"


@pytest.mark.parametrize(
    "role,origin", [("user", "message"), ("assistant", "message"), ("tool", "tool")]
)
def test_origin_follows_the_role(role, origin):
    transcripts = one(f"x\n{DNA_41}\n", role)
    assert extract_transcripts(transcripts).candidates[0].origin == origin
