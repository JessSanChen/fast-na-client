"""The HTTP layer, with a real server on a local port."""

import threading

import httpx
import pytest
from fastna_client import FastNAClient, QuerySequence
from fastna_client.testing import build_validators

from fastna_gateway import Worker
from tests.conftest import SEQ_A, SEQ_B, TOKEN, drain, payload


def headers(agent="agent-1", token=TOKEN):
    return {"x-account-id": agent, "x-api-key": token}


def test_login_is_checked(served):
    _, base, _ = served()
    assert httpx.get(f"{base}/api/usage").status_code == 400
    assert httpx.get(f"{base}/api/usage", headers=headers(token="wrong" * 6)).status_code == 401
    assert httpx.get(f"{base}/api/usage", headers=headers(agent="bad agent!")).status_code == 401
    assert httpx.get(f"{base}/api/usage", headers=headers()).status_code == 200
    assert (
        httpx.get(f"{base}/health").json()["status"] == "running"
    )  # open, for container health checks


def test_full_flow_with_fast_na_shaped_replies(served):
    gateway, base, _ = served()
    validators = build_validators()
    submit = httpx.post(f"{base}/api/", json=payload(("x", SEQ_A)), headers=headers())
    assert submit.status_code == 201 and submit.json()["status"] == "uploaded"
    assert "x-service-usage" not in submit.headers  # the example clients choke on the newer format
    rid = submit.json()["request_id"]

    pending = httpx.get(f"{base}/api/{rid}", headers=headers())
    assert (pending.status_code, pending.json()["status"]) == (202, "still processing file")
    drain(gateway)
    done = httpx.get(f"{base}/api/{rid}", headers=headers())
    assert done.status_code == 200
    validators["request"].validate(done.json())

    assert httpx.get(f"{base}/api/", headers=headers()).json() == [
        rid
    ]  # the "list" holds only this agent's ids
    assert httpx.get(f"{base}/api/", headers=headers("agent-2")).json() == []
    assert httpx.get(f"{base}/api/{rid}", headers=headers("agent-2")).status_code == 404
    assert httpx.delete(f"{base}/api/{rid}", headers=headers()).status_code == 204
    gone = httpx.get(f"{base}/api/{rid}", headers=headers())
    assert gone.status_code == 404 and gone.json() == {
        "detail": f"Request could not be found: {rid}"
    }


def test_errors_use_the_fast_na_detail_shape(served):
    _, base, _ = served()
    too_many = [{"id": f"s{i}", "sequence": SEQ_A + "A" * i} for i in range(21)]
    reply = httpx.post(f"{base}/api/", json=too_many, headers=headers())
    assert reply.status_code == 422 and "limit is 20" in reply.json()["detail"]
    assert httpx.post(f"{base}/api/", content=b"{not json", headers=headers()).status_code == 422
    assert httpx.get(f"{base}/nowhere", headers=headers()).status_code == 404
    assert httpx.put(f"{base}/api/x", headers=headers()).status_code in (404, 405, 501)


def test_oversized_bodies_are_refused(served):
    _, base, _ = served(max_body_bytes=200)
    reply = httpx.post(f"{base}/api/", json=payload(("x", SEQ_A + SEQ_B)), headers=headers())
    assert reply.status_code == 413


def test_the_path_prefix_is_configurable(served):
    _, base, _ = served(prefix="")
    assert "/scan" not in base
    assert httpx.get(f"{base}/api/usage", headers=headers()).status_code == 200


# -- an unmodified client, end to end ----------------------------------------------------------


@pytest.fixture
def running(served):
    gateway, base, _ = served()
    worker = Worker(gateway, idle_seconds=0.01)
    worker.start()
    yield gateway, base
    worker.stop()


def test_the_unmodified_client_works_through_the_gateway(running, fake):
    gateway, base = running
    client = FastNAClient("agent-1", TOKEN, base_url=base, min_interval=0.0)
    result = client.scan(
        [QuerySequence("x", SEQ_A), QuerySequence("y", SEQ_B)],
        poll_initial=0.02,
        poll_max=0.05,
        timeout=30,
    )
    assert result.all_screened and not result.flagged
    assert [v.query_id for v in result.verdicts] == ["x", "y"]
    assert (
        gateway.store.get_request(result.request_id) is None
    )  # the client deleted its own request
    assert fake.weekly_used == 2


def test_two_agents_at_once_each_get_their_own_answers(running, fake):
    gateway, base = running
    answers: dict[str, object] = {}

    def run(agent, seq):
        client = FastNAClient(agent, TOKEN, base_url=base, min_interval=0.0)
        answers[agent] = client.scan(
            [QuerySequence(agent, seq)], poll_initial=0.02, poll_max=0.05, timeout=30
        )

    threads = [
        threading.Thread(target=run, args=a) for a in (("agent-1", SEQ_A), ("agent-2", SEQ_B))
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert {a: [v.query_id for v in r.verdicts] for a, r in answers.items()} == {
        "agent-1": ["agent-1"],
        "agent-2": ["agent-2"],
    }
    assert fake.weekly_used == 2 and len(fake.submitted) <= 2


def test_double_slashes_in_paths_are_tolerated_like_the_real_service(served):
    gateway, base, _ = served()
    rid = httpx.post(f"{base}//api/", json=payload(("x", SEQ_A)), headers=headers()).json()[
        "request_id"
    ]
    drain(gateway)
    assert httpx.get(f"{base}/api//{rid}", headers=headers()).status_code == 200
    assert httpx.delete(f"{base}/api//{rid}", headers=headers()).status_code == 204
