"""Keep the fake honest: its replies, and the recorded real ones, must satisfy the official schema."""

import json

import pytest

from fastna_client import QuerySequence
from tests.conftest import RECORDED, SEQ_A, SEQ_B, load_json
from tests.schema_contract import build_validators


@pytest.fixture(scope="module")
def validators():
    return build_validators(load_json(RECORDED / "openapi.json"))


def test_recorded_real_result_matches_schema(validators):
    validators["request"].validate(load_json(RECORDED / "scan_result_two_harmless_sequences.json"))


def test_validator_actually_rejects_bad_replies(validators):
    assert not validators["request"].is_valid(
        {"request_id": "r", "status": "complete"}
    )  # results required
    assert not validators["request"].is_valid(
        {"request_id": "r", "status": "finished"}
    )  # not in enum


def test_fake_replies_match_schema(client, fake, validators):
    fake.faults.flag_ids = {"flagged"}
    submission = client.submit([QuerySequence("flagged", SEQ_A), QuerySequence("clear", SEQ_B)])
    validators["request"].validate(submission.raw)
    fake.clock.sleep(10)
    complete = client.get(submission.request_id).raw
    validators["request"].validate(complete)  # includes the synthetic flagged region
    assert complete["results"]["query_summaries"][0]["cluster_match_regions"], (
        "flagged path not exercised"
    )
    json.dumps(complete)
