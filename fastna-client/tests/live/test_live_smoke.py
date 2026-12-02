"""Live checks against the real FAST-NA Cloud API. Opt in with FASTNA_LIVE=1.

Cost: ONE sequence of weekly quota in total (the round-trip test). Everything else is free: health, usage,
unknown ids, and a rejected submission (rejections do not count against quota - observed 2026-11-28).
Tests skip themselves if fewer than RESERVE sequences would remain afterwards. Calls are spaced by the
documented 5 seconds, so the whole file takes about a minute.
"""

import pytest

from fastna_client import FastNAClient, InvalidInputError, NotFoundError, QuerySequence, read_fasta
from tests.conftest import REPO

pytestmark = pytest.mark.live
RESERVE = 10  # never let live tests take the remaining weekly sequences below this


@pytest.fixture(scope="module")
def live():
    with FastNAClient() as client:
        yield client


def _remaining(client) -> int | None:
    weekly = client.usage().find("sequences", "weekly")
    return weekly.remaining if weekly else None


def test_health(live):
    assert live.health()["status"] == "running"


def test_usage_reports_the_limits_we_rely_on(live):
    report = live.usage()
    assert report.plan
    assert report.find("sequences", "weekly").limit is not None
    assert report.find("bases", "per-request").limit is not None


def test_unknown_request_id_is_not_found(live):
    with pytest.raises(NotFoundError):
        live.get("00000000-0000-0000-0000-000000000000")


def test_rejected_input_costs_nothing(live):
    before = live.usage().find("sequences", "weekly").used
    with pytest.raises(InvalidInputError) as caught:
        live.submit([QuerySequence("bad", "ACGTXJ" * 10)])
    assert "bad" in caught.value.detail
    assert live.usage().find("sequences", "weekly").used == before


def test_one_harmless_sequence_round_trip(live):
    left = _remaining(live)
    if left is None or left - 1 < RESERVE:
        pytest.skip(f"only {left} weekly sequences left; keeping a reserve of {RESERVE}")
    record = read_fasta(REPO / "testdata" / "harmless_valid.fasta")[-1]  # seeded random bases
    result = live.scan([QuerySequence("live_smoke", record.sequence[:300])])
    assert result.all_screened and not result.flagged
    assert [v.query_id for v in result.verdicts] == ["live_smoke"]
    with pytest.raises(NotFoundError):  # the client deleted its own request
        live.get(result.request_id)
