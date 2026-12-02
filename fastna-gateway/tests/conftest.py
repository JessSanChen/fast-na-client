from __future__ import annotations

import threading
from dataclasses import replace

import pytest
from fastna_client.testing import FakeFastNA

from fastna_gateway import AuditLog, Config, Gateway, Limits, Store, make_server

TOKEN = "t" * 24
SEQ_A = "ATGACCGGTCTAAGCTTGCAGGATCCATTGACGTCAGGTACCGAATTCGTTA" * 2
SEQ_B = "GGCATTCGATCGGATCCTAGGCTAACGTTAGCCGATATCGGCTAGTCAGGCA" * 2
SEQ_C = "TTGACCGATCGGATAGCTAGGCTTAAGCCGGATATCGCGATTAGCCGATCGA" * 2


def payload(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"id": i, "sequence": s} for i, s in pairs]


def drain(gateway: Gateway, limit: int = 50) -> int:
    """Run the worker until the queue is empty. Returns how many batches ran."""
    batches = 0
    while gateway.process_once():
        batches += 1
        assert batches < limit, "worker never settles"
    return batches


@pytest.fixture
def fake() -> FakeFastNA:
    return FakeFastNA()


@pytest.fixture
def make_gateway(fake, tmp_path):
    """Factory returning (gateway, config). Pass db=... to reopen the same database."""

    def build(db=None, limits: Limits | None = None, **overrides):
        config = Config(
            tokens=(TOKEN,),
            port=0,
            db_path=str(db or tmp_path / "gateway.sqlite3"),
            audit_log=str(tmp_path / "audit.jsonl"),
            limits=limits or Limits(),
        )
        config = replace(config, **overrides)
        gateway = Gateway(
            config,
            fake.new_client(),
            Store(config.db_path),
            AuditLog(config.audit_log),
            clock=fake.clock.now,
        )
        return gateway, config

    return build


@pytest.fixture
def gw(make_gateway) -> Gateway:
    return make_gateway()[0]


@pytest.fixture
def served(make_gateway):
    """A real HTTP server (no worker thread: tests drive the worker themselves)."""
    started = []

    def start(**kwargs):
        gateway, config = make_gateway(**kwargs)
        server = make_server(gateway, config)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        started.append(server)
        return gateway, f"http://127.0.0.1:{server.server_address[1]}{config.prefix}", config

    yield start
    for server in started:
        server.shutdown()
        server.server_close()
