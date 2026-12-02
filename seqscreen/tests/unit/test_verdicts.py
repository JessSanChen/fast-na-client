"""The verdict mappings. docs/VERDICTS.md is the human-readable version of these tables."""

import pytest

from seqscreen.protein import backtranslate
from seqscreen.verdicts import (
    COMMEC_STATUS,
    Outcome,
    Reason,
    Region,
    VendorVerdict,
    from_commec,
    from_fastna,
    worst,
)


@pytest.mark.parametrize(
    "status,outcome",
    [("no match", Outcome.CLEAR), ("match", Outcome.FLAGGED), ("error", Outcome.UNSCREENED)],
)
def test_fastna_statuses(status, outcome):
    assert from_fastna(status).outcome is outcome


@pytest.mark.parametrize(
    "status,outcome,reason",
    [
        ("Pass", Outcome.CLEAR, None),
        ("Warning (Cleared)", Outcome.CLEAR, None),
        ("Flag (Cleared)", Outcome.CLEAR, None),
        ("Warning", Outcome.WARNING, None),
        ("Flag", Outcome.FLAGGED, None),
        ("Pass (Skipped Taxonomy)", Outcome.UNSCREENED, Reason.PARTIAL_SCREEN),
        ("Skip", Outcome.UNSCREENED, Reason.SKIPPED),
        ("Skip (too short)", Outcome.UNSCREENED, Reason.TOO_SHORT),
        ("Skip (too long)", Outcome.UNSCREENED, Reason.TOO_LONG),
        ("Incomplete", Outcome.UNSCREENED, Reason.INCOMPLETE),
        ("Error", Outcome.UNSCREENED, Reason.VENDOR_ERROR),
        ("-", Outcome.UNSCREENED, Reason.UNKNOWN),
    ],
)
def test_commec_statuses(status, outcome, reason):
    verdict = from_commec(status)
    assert (verdict.outcome, verdict.reason) == (outcome, reason)


def test_every_commec_status_is_covered_by_the_table_above():
    assert len(COMMEC_STATUS) == 12  # commec v2.1.0 ScreenStatus has exactly these members


@pytest.mark.parametrize("make", [from_fastna, from_commec])
def test_unknown_statuses_fail_closed(make):
    verdict = make("something new")
    assert verdict.outcome is Outcome.UNSCREENED and verdict.reason is Reason.UNKNOWN


def test_unscreened_is_never_clear_and_flags_win():
    assert worst([Outcome.CLEAR, Outcome.UNSCREENED]) is Outcome.UNSCREENED
    assert worst([Outcome.CLEAR, Outcome.WARNING, Outcome.UNSCREENED]) is Outcome.WARNING
    assert worst([Outcome.UNSCREENED, Outcome.FLAGGED, Outcome.CLEAR]) is Outcome.FLAGGED
    assert worst([]) is Outcome.UNSCREENED


def test_verdicts_round_trip_through_json_form():
    verdict = VendorVerdict(
        "fastna", Outcome.FLAGGED, None, "d", (Region(1, 30, "cluster"),), {"rule_set": "x"}
    )
    assert VendorVerdict.from_dict(verdict.to_dict()) == verdict


def test_back_translation_keeps_the_protein():
    assert backtranslate("MSK*") == "ATGAGCAAATAA"
    assert backtranslate("MXK") == "ATGNNNAAA"
