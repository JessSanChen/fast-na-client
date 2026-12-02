import pytest

from fastna_client import QuerySequence, format_fasta, parse_fasta


def test_parses_multiline_records_and_ignores_header_description():
    text = ">seq1 some description\nACGT\nacgt\n\n>seq2\nTTTT\n"
    assert parse_fasta(text) == [QuerySequence("seq1", "ACGTacgt"), QuerySequence("seq2", "TTTT")]


def test_round_trip():
    records = [QuerySequence("a", "ACGT" * 40), QuerySequence("b", "TTTT")]
    assert parse_fasta(format_fasta(records)) == records


@pytest.mark.parametrize(
    "text",
    ["ACGT\n", ">\nACGT\n", ">a\n>b\nACGT\n", ">a\nAC\n>a\nGT\n"],
    ids=["no header", "empty id", "empty record", "duplicate id"],
)
def test_rejects_malformed_fasta(text):
    with pytest.raises(ValueError):
        parse_fasta(text)
