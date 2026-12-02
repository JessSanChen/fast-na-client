from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

from fastna_client import FastNAClient, RetryPolicy
from tests.fakes.fake_fastna import FakeFastNA

REPO = Path(__file__).resolve().parents[1]
RECORDED = REPO / "docs" / "api-snapshots" / "2026-12-02"  # replies recorded from the real service
SYNTHETIC = Path(__file__).parent / "fixtures" / "synthetic"  # hand-made, labelled as such

# Harmless demo sequences (random bases; no organism data).
SEQ_A = "ATGACCGGTCTAAGCTTGCAGGATCCATTGACGTCAGGTACCGAATTCGTTA" * 2
SEQ_B = "GGCATTCGATCGGATCCTAGGCTAACGTTAGCCGATATCGGCTAGTCAGGCA" * 2


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf8"))


@pytest.fixture
def fake() -> FakeFastNA:
    return FakeFastNA()


@pytest.fixture
def make_client(fake):
    """Factory: clients wired to the fake server and its virtual clock."""

    def build(**overrides) -> FastNAClient:
        options = {
            "account_id": fake.account_id,
            "api_key": fake.api_key,
            "base_url": "https://fake.invalid/scan",
            "min_interval": 5.0,
            "retry": RetryPolicy(jitter=0.0),
            "http_client": httpx.Client(transport=fake.transport()),
            "clock": fake.clock.now,
            "sleep": fake.clock.sleep,
        }
        options.update(overrides)
        return FastNAClient(**options)

    return build


@pytest.fixture
def client(make_client) -> FastNAClient:
    return make_client()


def pytest_collection_modifyitems(config, items):
    if os.environ.get("FASTNA_LIVE") == "1":
        return
    skip = pytest.mark.skip(reason="live test: set FASTNA_LIVE=1 (spends weekly sequence quota)")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)
