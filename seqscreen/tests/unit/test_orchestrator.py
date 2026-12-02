import json

import pytest
from fastna_client import QuerySequence

from seqscreen import (
    Outcome,
    Reason,
    ResultCache,
    extract_transcripts,
    load_transcripts,
    screen_candidates,
    write_results,
)
from seqscreen.adapters import FastNAScreener
from seqscreen.extract import Candidate
from seqscreen.protein import backtranslate
from tests.conftest import REPO

SAMPLE = REPO / "examples" / "sample_transcripts.json"


@pytest.fixture
def candidates():
    return extract_transcripts(
        load_transcripts(SAMPLE)
    ).candidates  # 12 unique sequences, 2,946 bases


def screener_for(make_client, **options):
    options.setdefault("reserve", 0)
    return FastNAScreener(make_client(), **options)


def run(make_client, candidates, **kwargs):
    return screen_candidates(candidates, [screener_for(make_client)], **kwargs)


def posts(fake):
    return [p for m, p, _ in fake.calls if m == "POST"]


def test_each_unique_sequence_is_screened_once_in_requests_that_fit_the_plan(
    make_client, fake, candidates
):
    report = run(make_client, candidates)
    assert fake.weekly_used == 12
    assert len(posts(fake)) == 2  # 2,946 bases cannot fit one 2,000-base request
    assert all(len(sum(([r["sequence"]] for r in batch), [])) for batch in fake.submitted)
    assert all(sum(len(r["sequence"]) for r in batch) <= 2000 for batch in fake.submitted)
    assert report.counts() == {"clear": 12}


def test_duplicates_across_transcripts_cost_one_screen(make_client, fake, candidates):
    clone = Candidate(
        "copy#1",
        **{
            k: getattr(candidates[0], k)
            for k in ("kind", "sequence", "spans", "origin", "label", "flags")
        },
    )
    report = run(make_client, [*candidates, clone])
    assert fake.weekly_used == 12 and report.unique == 12 and len(report.records) == 13


def test_protein_is_back_translated_before_it_is_sent(make_client, fake, candidates):
    protein = next(c for c in candidates if c.kind == "protein")
    run(make_client, [protein])
    sent = [r["sequence"] for batch in fake.submitted for r in batch]
    assert sent == [backtranslate(protein.sequence)]


def test_cache_makes_a_second_run_free(make_client, fake, candidates, tmp_path):
    cache_path = tmp_path / "cache.jsonl"
    run(make_client, candidates, cache=ResultCache(cache_path))
    before = len(posts(fake))
    again = run(make_client, candidates, cache=ResultCache(cache_path))  # reloaded from disk
    assert len(posts(fake)) == before and again.counts() == {"clear": 12}


def test_running_out_of_budget_leaves_the_rest_visibly_unscreened_and_uncached(
    make_client, fake, candidates, tmp_path
):
    fake.weekly_limit = 5
    cache_path = tmp_path / "cache.jsonl"
    report = run(make_client, candidates, cache=ResultCache(cache_path))
    assert fake.weekly_used == 5
    assert report.counts() == {"clear": 5, "unscreened": 7}
    assert {v.reason for r in report.records for v in r.verdicts.values() if v.reason} == {
        Reason.QUOTA
    }
    assert len(cache_path.read_text().splitlines()) == 5  # unscreened results are never cached


def test_reserve_is_never_spent(make_client, fake, candidates):
    screener = FastNAScreener(make_client(), reserve=45)  # 50 per week, so 5 usable
    report = screen_candidates(candidates, [screener])
    assert fake.weekly_used == 5 and report.counts()["unscreened"] == 7


def test_max_new_caps_spending_below_the_budget(make_client, fake, candidates):
    run(make_client, candidates, max_new_sequences=3)
    assert fake.weekly_used == 3


def test_sequences_longer_than_the_plan_allows_are_not_sent(make_client, fake, candidates):
    fake.max_bases_per_request = 300
    report = run(make_client, candidates)
    too_long = [
        r for r in report.records if any(v.reason is Reason.TOO_LONG for v in r.verdicts.values())
    ]
    assert too_long and all(len(r.candidate.dna_for_screening()) > 300 for r in too_long)
    assert fake.weekly_used == len(candidates) - len(too_long)


def test_one_invalid_sequence_does_not_sink_the_rest_of_its_request(make_client, fake, candidates):
    bad = Candidate("bad#1", "dna", "ACGT" * 11 + "J", (), "message", None)
    report = run(make_client, [bad, *candidates[:3]])
    by_id = {r.candidate.candidate_id: r for r in report.records}
    assert by_id["bad#1"].outcome is Outcome.UNSCREENED
    assert by_id["bad#1"].verdicts["fastna"].reason is Reason.INVALID_INPUT
    assert fake.weekly_used == 3  # the rejection cost nothing
    assert {r.outcome for k, r in by_id.items() if k != "bad#1"} == {Outcome.CLEAR}


def test_a_flag_is_reported_with_its_region(make_client, fake, candidates):
    first = candidates[0]
    fake.faults.flag_ids = {f"c0_{first.sha256[:10]}"}
    report = run(make_client, candidates)
    flagged = [r for r in report.records if r.outcome is Outcome.FLAGGED]
    assert [r.candidate.candidate_id for r in flagged] == [first.candidate_id]
    region = flagged[0].verdicts["fastna"].regions[0]
    assert (region.start, region.label) == (1, "Synthetic test cluster (not a real organism)")


def test_an_ambiguous_submit_failure_is_recorded_not_retried(make_client, fake, candidates):
    fake.faults.queued = [("POST", 500, {})]
    report = run(make_client, candidates)
    failed = [r for r in report.records if r.outcome is Outcome.UNSCREENED]
    assert failed and all("may have used quota" in r.verdicts["fastna"].detail for r in failed)
    assert (
        len(posts(fake)) == 2
    )  # first batch failed once and was not retried; second batch went through


def test_dry_run_sends_nothing_and_reports_the_plan(make_client, fake, candidates):
    report = run(make_client, candidates, dry_run=True)
    assert posts(fake) == [] and fake.weekly_used == 0
    assert report.plan["fastna"]["to_screen"] == 12 and report.plan["fastna"]["requests"] == 2
    assert all(r.outcome is Outcome.UNSCREENED for r in report.records)


def test_results_file_holds_hashes_and_places_but_not_sequences(
    make_client, fake, candidates, tmp_path
):
    report = run(make_client, candidates)
    path = tmp_path / "out.jsonl"
    write_results(report, path)
    text = path.read_text()
    assert not any(c.sequence in text for c in candidates)
    rows = [json.loads(line) for line in text.splitlines()]
    assert len(rows) == 12 and all(r["sha256"] and r["spans"] for r in rows)
    write_results(report, path, include_sequences=True)
    assert candidates[0].sequence in path.read_text()


def test_unused_import_guard():
    assert QuerySequence  # keeps the import honest for type-checkers
