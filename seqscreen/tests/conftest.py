from __future__ import annotations

from pathlib import Path

import pytest

from fastna_client.testing import FakeFastNA

REPO = Path(__file__).resolve().parents[1]  # the seqscreen folder


@pytest.fixture
def fake() -> FakeFastNA:
    return FakeFastNA()


@pytest.fixture
def make_client(fake):
    return fake.new_client
