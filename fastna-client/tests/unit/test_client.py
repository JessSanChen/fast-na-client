"""Behaviour of the client against the fake server, in virtual time."""

import json

import pytest

from fastna_client import (
    AuthError,
    ConfigError,
    FastNAClient,
    InvalidInputError,
    NotFoundError,
    ProtocolError,
    QuerySequence,
    RateLimitedError,
    RetryPolicy,
    ScanTimeoutError,
    ServerError,
    SubmissionStateUnknown,
)
from tests.conftest import SEQ_A, SEQ_B

PAIR = [QuerySequence("a", SEQ_A), QuerySequence("b", SEQ_B)]


# -- the happy path and what the client must never do ------------------------------------------


def test_scan_returns_clear_result_and_deletes_only_its_own_request(client, fake):
    result = client.scan(PAIR)
    assert result.all_screened and not result.flagged
    assert [v.query_id for v in result.verdicts] == ["a", "b"]
    assert fake.requests == {}


def test_never_reads_the_account_wide_list(client, fake):
    client.scan(PAIR)
    assert "/scan/api/" not in fake.paths_called("GET")


def test_leaves_other_callers_requests_alone(make_client, fake):
    """Regression for the example client, which deleted every finished request it did not submit."""
    other = make_client()
    theirs = other.submit([QuerySequence("x", SEQ_A)]).request_id
    make_client().scan([QuerySequence("y", SEQ_B)])
    assert theirs in fake.requests
    assert not any(
        theirs in path for path in fake.paths_called("DELETE") + fake.paths_called("GET")
    )


def test_flagged_result_exposes_regions(client, fake):
    fake.faults.flag_ids = {"a"}
    result = client.scan(PAIR)
    assert result.flagged and result.all_screened
    region = result.verdict_for("a").regions[0]
    assert (region.cluster_id, region.query_start) == ("FAKE_CLUSTER_1", 1)
    assert not result.verdict_for("b").flagged


def test_a_sequence_the_server_could_not_screen_is_not_clear(client, fake):
    fake.faults.error_ids = {"b"}
    result = client.scan(PAIR)
    assert not result.flagged
    assert not result.all_screened


def test_calls_are_spaced_by_the_documented_interval(client, fake):
    client.scan(PAIR)
    times = [t for _, _, t in fake.calls]
    assert len(times) >= 3
    assert all(
        later - earlier >= 5.0 - 1e-9 for earlier, later in zip(times, times[1:], strict=False)
    )


# -- input problems ----------------------------------------------------------------------------


def test_rejected_input_raises_with_server_detail_and_spends_nothing(client, fake):
    with pytest.raises(InvalidInputError) as caught:
        client.submit([QuerySequence("bad", "ACGTXXJ"), QuerySequence("ok", SEQ_A)])
    assert caught.value.status_code == 422
    assert caught.value.detail == {"bad": ["Invalid DNA nucleotide codes: J, X"]}
    assert fake.weekly_used == 0
    assert fake.paths_called("POST") == ["/scan/api/"]  # sent once, not retried


@pytest.mark.parametrize(
    "records",
    [[], [QuerySequence("a", "ACGT"), QuerySequence("a", "TTTT")], [QuerySequence("a", "")]],
    ids=["empty", "duplicate ids", "empty sequence"],
)
def test_obviously_bad_input_fails_locally_without_a_call(client, fake, records):
    with pytest.raises(ValueError):
        client.submit(records)
    assert fake.calls == []


def test_unsafe_request_ids_are_refused_without_a_call(client, fake):
    with pytest.raises(ValueError):
        client.get("../../etc/passwd")
    assert fake.calls == []


# -- retries and the ambiguous-submit rule -----------------------------------------------------


def test_get_retries_429_and_honours_retry_after(client, fake):
    fake.faults.queued = [("GET", 429, {"Retry-After": "7"})]
    assert client.health()["status"] == "running"
    assert fake.clock.sleeps == [7.0]


def test_get_retries_server_errors(client, fake):
    fake.faults.queued = [("GET", 502, {}), ("GET", 500, {})]
    assert client.health()["status"] == "running"
    assert len(fake.paths_called("GET")) == 3


def test_persistent_429_raises_rate_limited(make_client, fake):
    client = make_client(retry=RetryPolicy(max_attempts=3, jitter=0.0))
    fake.faults.queued = [("GET", 429, {})] * 3
    with pytest.raises(RateLimitedError):
        client.health()


def test_persistent_5xx_raises_server_error(make_client, fake):
    client = make_client(retry=RetryPolicy(max_attempts=2, jitter=0.0))
    fake.faults.queued = [("GET", 503, {})] * 2
    with pytest.raises(ServerError):
        client.health()


def test_submit_is_not_retried_after_an_ambiguous_500(client, fake):
    """A blind retry could submit twice and spend quota twice."""
    fake.faults.queued = [("POST", 500, {})]
    with pytest.raises(SubmissionStateUnknown):
        client.submit(PAIR)
    assert fake.paths_called("POST") == ["/scan/api/"]
    assert fake.weekly_used == 0


@pytest.mark.parametrize("status", [429, 503])
def test_submit_is_retried_when_the_server_clearly_did_not_take_it(client, fake, status):
    fake.faults.queued = [("POST", status, {})]
    submission = client.submit(PAIR)
    assert len(fake.paths_called("POST")) == 2
    assert fake.weekly_used == 2  # spent once, not twice
    assert submission.status == "uploaded"


def test_auth_errors_are_not_retried_and_never_leak_the_key(make_client, fake):
    client = make_client(api_key="wrong-key-do-not-leak")
    with pytest.raises(AuthError) as caught:
        client.health()
    assert len(fake.calls) == 1
    assert "wrong-key-do-not-leak" not in str(caught.value)
    assert "wrong-key-do-not-leak" not in repr(client)


# -- the behaviours Evan reported (reproduced here only in the fake; see docs/FINDINGS.md) -----


def test_tolerates_a_transient_404_while_a_scan_is_processing(client, fake):
    fake.faults.transient_404_seconds = 20.0
    assert client.scan(PAIR).all_screened


def test_a_persistent_404_eventually_raises(client, fake):
    fake.faults.transient_404_seconds = 1e9
    with pytest.raises(NotFoundError):
        client.scan(PAIR, not_found_grace=30.0, timeout=10_000.0)


def test_a_stuck_scan_times_out_and_cleans_up_after_itself(client, fake):
    fake.faults.stuck = True
    with pytest.raises(ScanTimeoutError) as caught:
        client.scan(PAIR, timeout=60.0)
    assert caught.value.request_id
    assert fake.requests == {}


def test_complete_without_results_is_a_protocol_error(client, fake, monkeypatch):
    submission = client.submit(PAIR)
    monkeypatch.setattr(
        fake, "_result_payload", lambda rid, records: {"request_id": rid, "status": "complete"}
    )
    fake.clock.sleep(10)
    with pytest.raises(ProtocolError):
        client.wait(submission.request_id)


# -- usage reports -----------------------------------------------------------------------------


@pytest.mark.parametrize("shape", ["dict", "list"])
def test_usage_is_read_in_either_shape(client, fake, shape):
    fake.faults.usage_shape = shape
    report = client.usage()
    assert report.find("sequences", "weekly").remaining == 50
    assert report.find("bases", "per-request").limit == 2000


@pytest.mark.parametrize("shape", ["dict", "list"])
def test_usage_header_after_submit_is_parsed_in_either_shape(client, fake, shape):
    fake.faults.usage_shape = shape
    submission = client.submit(PAIR)
    assert submission.usage.find("sequences", "weekly").used == 2
    assert client.last_usage.find("sequences", "weekly").remaining == 48


@pytest.mark.parametrize("header", ["garbage", None])
def test_a_bad_or_missing_usage_header_never_breaks_a_scan(client, fake, header):
    fake.faults.usage_header = header
    assert client.scan(PAIR).all_screened


# -- archiving, deleting, configuration --------------------------------------------------------


def test_raw_result_is_archived_before_the_server_copy_is_deleted(client, fake, tmp_path):
    result = client.scan(PAIR, archive_dir=tmp_path / "out")
    saved = json.loads((tmp_path / "out" / f"{result.request_id}.json").read_text())
    assert saved["response"] == result.raw
    assert fake.requests == {}


def test_if_archiving_fails_the_server_copy_is_kept(client, fake, tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x")
    with pytest.raises(OSError):
        client.scan(PAIR, archive_dir=blocker / "sub")
    assert len(fake.requests) == 1


def test_delete_and_get_for_unknown_ids(client):
    unknown = "00000000-0000-0000-0000-00000000dead"
    assert client.delete(unknown) is False
    with pytest.raises(NotFoundError):
        client.get(unknown)


def test_missing_credentials_are_a_config_error(monkeypatch):
    monkeypatch.delenv("FASTNA_USER_ID", raising=False)
    monkeypatch.delenv("FASTNA_API_KEY", raising=False)
    with pytest.raises(ConfigError):
        FastNAClient()


# -- in-progress state, as observed against the real service on 2026-12-02 ---------------------


def test_in_progress_is_a_202_with_still_processing_file(client, fake):
    fake.faults.processing_seconds = 100.0
    state = client.get(client.submit(PAIR).request_id)
    assert not state.done
    assert state.status == "still processing file"


def test_waiting_through_in_progress_states_raises_no_warnings(client, fake, caplog):
    fake.faults.processing_seconds = 12.0  # two in-progress polls at the 5 s spacing
    with caplog.at_level("WARNING"):
        assert client.scan(PAIR).all_screened
    assert "unrecognised" not in caplog.text
