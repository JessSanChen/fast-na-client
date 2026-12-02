"""Gateway behaviour against the fake FAST-NA, in virtual time."""

import json

import pytest
from fastna_client import parse_usage
from fastna_client.testing import build_validators

from fastna_gateway import GatewayError, Limits
from tests.conftest import SEQ_A, SEQ_B, SEQ_C, drain, payload


@pytest.fixture(scope="module")
def validators():
    return build_validators()


def results(gw, agent, request_id):
    status, body = gw.get(agent, request_id)
    assert status == 200, body
    return body


# -- the happy path ----------------------------------------------------------------------------


def test_a_request_is_in_progress_then_complete_and_matches_the_fast_na_schema(gw, validators):
    rid = gw.submit("agent-1", payload(("x", SEQ_A), ("y", SEQ_B)))
    status, body = gw.get("agent-1", rid)
    assert (status, body["status"]) == (202, "still processing file")
    drain(gw)
    body = results(gw, "agent-1", rid)
    validators["request"].validate(body)
    summaries = body["results"]["query_summaries"]
    assert [(s["query_id"], s["status"]) for s in summaries] == [
        ("x", "no match"),
        ("y", "no match"),
    ]
    assert body["results"]["rule_set_version"] == "fake-manifest"


def test_several_agents_share_one_upstream_request(gw, fake):
    ids = {
        a: gw.submit(a, payload(("s", s))) for a, s in [("a1", SEQ_A), ("a2", SEQ_B), ("a3", SEQ_C)]
    }
    assert drain(gw) == 1
    assert len(fake.submitted) == 1 and len(fake.submitted[0]) == 3
    for agent, rid in ids.items():
        assert [s["query_id"] for s in results(gw, agent, rid)["results"]["query_summaries"]] == [
            "s"
        ]


def test_identical_sequences_from_different_agents_are_screened_once(gw, fake):
    r1, r2 = gw.submit("a1", payload(("p", SEQ_A))), gw.submit("a2", payload(("q", SEQ_A)))
    drain(gw)
    assert len(fake.submitted[0]) == 1 and fake.weekly_used == 1
    assert results(gw, "a1", r1)["results"]["query_summaries"][0]["query_id"] == "p"
    assert results(gw, "a2", r2)["results"]["query_summaries"][0]["query_id"] == "q"


def test_a_flag_reaches_the_agent_with_its_regions(gw, fake, validators):
    fake.faults.flag_ids = {"g0"}
    rid = gw.submit("a1", payload(("mine", SEQ_A)))
    drain(gw)
    body = results(gw, "a1", rid)
    validators["request"].validate(body)
    summary = body["results"]["query_summaries"][0]
    assert summary["status"] == "match" and summary["query_id"] == "mine"
    assert summary["cluster_match_regions"][0]["match_cluster"]["cluster_id"] == "FAKE_CLUSTER_1"


# -- cache -------------------------------------------------------------------------------------


def test_a_repeat_is_answered_from_the_cache_without_touching_upstream(gw, fake):
    gw.submit("a1", payload(("x", SEQ_A)))
    drain(gw)
    calls = len(fake.calls)
    again = gw.submit("a1", payload(("renamed", SEQ_A)))
    status, body = gw.get("a1", again)
    assert status == 200 and body["results"]["query_summaries"][0]["query_id"] == "renamed"
    assert len(fake.calls) == calls and drain(gw) == 0


def test_cache_entries_expire(make_gateway, fake):
    gw, config = make_gateway(cache_ttl_seconds=100.0)
    gw.submit("a1", payload(("x", SEQ_A)))
    drain(gw)
    fake.clock.sleep(config.cache_ttl_seconds + 1)
    rid = gw.submit("a1", payload(("x", SEQ_A)))
    assert gw.get("a1", rid)[0] == 202  # had to be screened again


def test_a_newer_rule_set_invalidates_older_cached_verdicts(gw):
    gw.submit("a1", payload(("x", SEQ_A)))
    drain(gw)
    gw.store.meta_set("latest_rule_set", "a-newer-manifest")
    assert gw.get("a1", gw.submit("a1", payload(("x", SEQ_A))))[0] == 202


# -- isolation and limits ----------------------------------------------------------------------


def test_agents_cannot_see_or_delete_each_others_requests(gw):
    rid = gw.submit("a1", payload(("x", SEQ_A)))
    drain(gw)
    for action in (gw.get, gw.delete):
        with pytest.raises(GatewayError) as caught:
            action("a2", rid)
        assert caught.value.status == 404
    assert gw.ready("a2") == [] and gw.ready("a1") == [rid]


def test_delete_removes_the_request(gw):
    rid = gw.submit("a1", payload(("x", SEQ_A)))
    drain(gw)
    gw.delete("a1", rid)
    with pytest.raises(GatewayError) as caught:
        gw.get("a1", rid)
    assert caught.value.status == 404


@pytest.mark.parametrize(
    "body,fragment",
    [
        ([], "non-empty"),
        ("text", "non-empty"),
        ([{"id": "a"}], "string id and a string sequence"),
        ([{"id": "a", "sequence": SEQ_A}, {"id": "a", "sequence": SEQ_B}], "unique"),
        ([{"id": "a", "sequence": "  "}], "must not be empty"),
        (
            [{"id": f"s{i}", "sequence": SEQ_A + "A" * i} for i in range(21)],
            "limit is 20 per request",
        ),
    ],
)
def test_bad_requests_get_a_readable_422(gw, body, fragment):
    with pytest.raises(GatewayError) as caught:
        gw.submit("a1", body)
    assert caught.value.status == 422 and fragment in caught.value.detail


def test_the_base_limit_is_enforced_with_advice(make_gateway):
    gw, _ = make_gateway(limits=Limits(max_bases_per_request=150))
    with pytest.raises(GatewayError) as caught:
        gw.submit("a1", payload(("x", SEQ_A + SEQ_B)))  # 208 bases
    assert (
        caught.value.status == 422
        and "limit is 150" in caught.value.detail
        and "genomes" in caught.value.detail
    )


def test_the_plan_limit_is_enforced_once_known(gw, fake):
    fake.max_bases_per_request = 100
    gw.refresh_plan()
    with pytest.raises(GatewayError) as caught:
        gw.submit("a1", payload(("x", SEQ_A + SEQ_B)))
    assert caught.value.status == 422


def test_an_agent_has_a_lifetime_request_budget_even_after_deleting(make_gateway):
    gw, _ = make_gateway(limits=Limits(max_requests_per_agent=2))
    for i in range(2):
        rid = gw.submit("a1", payload((f"x{i}", SEQ_A + "A" * i)))
        drain(gw)
        gw.delete("a1", rid)
    with pytest.raises(GatewayError) as caught:
        gw.submit("a1", payload(("x3", SEQ_B)))
    assert caught.value.status == 429 and "all 2 of its requests" in caught.value.detail
    gw.submit("a2", payload(("x", SEQ_B)))  # another agent is unaffected


def test_one_request_in_flight_per_agent_by_default(gw):
    gw.submit("a1", payload(("x", SEQ_A)))
    with pytest.raises(GatewayError) as caught:
        gw.submit("a1", payload(("y", SEQ_B)))
    assert caught.value.status == 429 and "pending" in caught.value.detail
    drain(gw)
    gw.submit("a1", payload(("y", SEQ_B)))


# -- failing closed ----------------------------------------------------------------------------


def test_an_ambiguous_upstream_failure_is_an_error_never_a_clean_result(gw, fake, validators):
    fake.faults.queued = [("POST", 500, {})]
    rid = gw.submit("a1", payload(("x", SEQ_A)))
    drain(gw)
    body = results(gw, "a1", rid)
    validators["request"].validate(body)
    assert body["results"]["status"] == "error"
    assert body["results"]["query_summaries"][0]["status"] == "error"
    assert "may have used quota" in body["results"]["error_message"]
    assert fake.weekly_used == 0


def test_transient_upstream_trouble_is_retried_once_then_succeeds(gw, fake):
    fake.faults.queued = [("POST", 429, {})] * 6  # exhausts the client's own retries
    rid = gw.submit("a1", payload(("x", SEQ_A)))
    assert gw.process_once() and gw.get("a1", rid)[0] == 202  # failed once, requeued
    drain(gw)
    assert results(gw, "a1", rid)["results"]["query_summaries"][0]["status"] == "no match"


def test_persistent_upstream_trouble_ends_as_an_error(gw, fake):
    fake.faults.queued = [("POST", 429, {})] * 12
    rid = gw.submit("a1", payload(("x", SEQ_A)))
    drain(gw)
    summary = results(gw, "a1", rid)["results"]["query_summaries"][0]
    assert summary["status"] == "error" and "upstream unavailable" in summary["error_message"]


def test_one_agents_bad_sequence_does_not_sink_another_agents_request(gw, fake):
    bad = gw.submit("a1", payload(("bad", "ACGT" * 15 + "JJ")))
    good = gw.submit("a2", payload(("ok", SEQ_B)))
    drain(gw)
    bad_summary = results(gw, "a1", bad)["results"]["query_summaries"][0]
    assert (
        bad_summary["status"] == "error"
        and "Invalid DNA nucleotide codes" in bad_summary["error_message"]
    )
    assert results(gw, "a2", good)["results"]["query_summaries"][0]["status"] == "no match"
    assert fake.weekly_used == 1


def test_the_weekly_reserve_is_never_spent(make_gateway, fake):
    fake.weekly_limit = 12  # reserve of 10 leaves 2
    gw, _ = make_gateway()
    ids = {
        a: gw.submit(a, payload(("s", s))) for a, s in [("a1", SEQ_A), ("a2", SEQ_B), ("a3", SEQ_C)]
    }
    drain(gw)
    statuses = sorted(
        results(gw, a, r)["results"]["query_summaries"][0]["status"] for a, r in ids.items()
    )
    assert statuses == ["error", "no match", "no match"] and fake.weekly_used == 2


def test_a_sequence_that_can_never_fit_a_request_fails_instead_of_looping(gw, fake):
    rid = gw.submit("a1", payload(("big", SEQ_A + SEQ_B)))  # plan unknown at submit time
    fake.max_bases_per_request = 100
    drain(gw)
    summary = results(gw, "a1", rid)["results"]["query_summaries"][0]
    assert (
        summary["status"] == "error" and "100" in summary["error_message"] and fake.weekly_used == 0
    )


def test_requests_in_flight_at_a_restart_fail_closed_and_are_not_resubmitted(
    make_gateway, fake, tmp_path
):
    db = tmp_path / "restart.sqlite3"
    first, _ = make_gateway(db=db)
    rid = first.submit("a1", payload(("x", SEQ_A)))
    queued = first.store.queued_records()
    first.store.mark(
        [(q["request_id"], q["idx"]) for q in queued], "inflight"
    )  # as if killed mid-batch
    second, _ = make_gateway(db=db)
    body = results(second, "a1", rid)
    assert body["results"]["query_summaries"][0]["status"] == "error"
    assert (
        "restarted" in body["results"]["error_message"]
        and drain(second) == 0
        and fake.weekly_used == 0
    )


# -- audit and usage ---------------------------------------------------------------------------


def audit_rows(tmp_path):
    return [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]


def test_audit_log_records_submissions_and_verdicts_without_sequence_text(gw, tmp_path):
    rid = gw.submit("a1", payload(("x", SEQ_A)))
    drain(gw)
    rows = audit_rows(tmp_path)
    assert {r["event"] for r in rows} >= {"submit", "batch", "verdict"}
    verdict = next(r for r in rows if r["event"] == "verdict")
    assert (verdict["agent"], verdict["request_id"], verdict["status"]) == ("a1", rid, "no match")
    assert SEQ_A not in (tmp_path / "audit.jsonl").read_text()


def test_sequence_text_is_logged_only_when_asked(make_gateway, tmp_path):
    gw, _ = make_gateway(log_sequences=True)
    gw.submit("a1", payload(("x", SEQ_A)))
    assert SEQ_A in (tmp_path / "audit.jsonl").read_text()


def test_usage_uses_the_same_shape_clients_already_parse(gw):
    gw.submit("a1", payload(("x", SEQ_A)))
    report = parse_usage(gw.usage("a1"))
    assert report.find("scans", "per-agent").limit == 20
    assert report.find("sequences", "per-request").limit == 20
