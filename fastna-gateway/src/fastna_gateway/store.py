"""SQLite persistence: requests, per-record state, per-agent budgets, the verdict cache."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id TEXT PRIMARY KEY, agent TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL,
    finished REAL, n_sequences INTEGER NOT NULL, n_bases INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS requests_agent ON requests(agent);
CREATE TABLE IF NOT EXISTS records (
    request_id TEXT NOT NULL, idx INTEGER NOT NULL, qid TEXT NOT NULL, sha TEXT NOT NULL,
    sequence TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    status TEXT, error TEXT NOT NULL DEFAULT '', summary TEXT, rule_set TEXT, software TEXT,
    cached INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (request_id, idx));
CREATE TABLE IF NOT EXISTS agents (
    agent TEXT PRIMARY KEY, requests_total INTEGER NOT NULL, sequences_total INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS cache (
    sha TEXT PRIMARY KEY, status TEXT NOT NULL, summary TEXT NOT NULL, rule_set TEXT NOT NULL,
    software TEXT NOT NULL, stored REAL NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

Row = dict[str, Any]


class Rejected(Exception):
    """A submission refused by an agent budget. ``status`` is the HTTP status to answer with."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


class Store:
    def __init__(self, path: str):
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.executescript(SCHEMA)

    @contextmanager
    def _txn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _rows(self, sql: str, args: Sequence[Any] = ()) -> list[Row]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def _one(self, sql: str, args: Sequence[Any] = ()) -> Row | None:
        rows = self._rows(sql, args)
        return rows[0] if rows else None

    # -- submissions -------------------------------------------------------------------------------

    def add_request(
        self,
        request_id: str,
        agent: str,
        records: Sequence[tuple[str, str, str]],  # (query id, sha256, sequence)
        now: float,
        max_requests: int | None,
        max_pending: int,
    ) -> None:
        with self._txn() as db:
            row = db.execute("SELECT requests_total FROM agents WHERE agent=?", (agent,)).fetchone()
            if max_requests is not None and row and row["requests_total"] >= max_requests:
                raise Rejected(429, f"agent {agent!r} has used all {max_requests} of its requests")
            pending = db.execute(
                "SELECT COUNT(*) FROM requests WHERE agent=? AND state!='complete'", (agent,)
            ).fetchone()[0]
            if pending >= max_pending:
                raise Rejected(
                    429,
                    f"agent {agent!r} already has {pending} pending request(s); "
                    f"wait for the result before submitting again (limit {max_pending})",
                )
            bases = sum(len(seq) for _, _, seq in records)
            db.execute(
                "INSERT INTO requests VALUES (?,?,?,?,NULL,?,?)",
                (request_id, agent, "queued", now, len(records), bases),
            )
            db.executemany(
                "INSERT INTO records (request_id, idx, qid, sha, sequence, state) VALUES (?,?,?,?,?,'queued')",
                [(request_id, i, qid, sha, seq) for i, (qid, sha, seq) in enumerate(records)],
            )
            db.execute(
                "INSERT INTO agents VALUES (?,1,?) ON CONFLICT(agent) DO UPDATE SET "
                "requests_total=requests_total+1, sequences_total=sequences_total+excluded.sequences_total",
                (agent, len(records)),
            )

    def get_request(self, request_id: str) -> Row | None:
        return self._one("SELECT * FROM requests WHERE id=?", (request_id,))

    def get_records(self, request_id: str) -> list[Row]:
        return self._rows("SELECT * FROM records WHERE request_id=? ORDER BY idx", (request_id,))

    def delete_request(self, request_id: str) -> bool:
        with self._txn() as db:
            db.execute("DELETE FROM records WHERE request_id=?", (request_id,))
            return db.execute("DELETE FROM requests WHERE id=?", (request_id,)).rowcount > 0

    def ready_ids(self, agent: str) -> list[str]:
        rows = self._rows(
            "SELECT id FROM requests WHERE agent=? AND state='complete' ORDER BY created", (agent,)
        )
        return [r["id"] for r in rows]

    def agent_usage(self, agent: str) -> Row:
        row = self._one("SELECT * FROM agents WHERE agent=?", (agent,)) or {
            "requests_total": 0,
            "sequences_total": 0,
        }
        pending = self._one(
            "SELECT COUNT(*) AS n FROM requests WHERE agent=? AND state!='complete'", (agent,)
        )
        return {**row, "pending": pending["n"] if pending else 0}

    def counts(self) -> Row:
        rows = self._rows("SELECT state, COUNT(*) AS n FROM records GROUP BY state")
        by_state = {r["state"]: r["n"] for r in rows}
        return {"queued": by_state.get("queued", 0), "inflight": by_state.get("inflight", 0)}

    # -- worker ------------------------------------------------------------------------------------

    def queued_records(self) -> list[Row]:
        return self._rows(
            "SELECT r.request_id, r.idx, r.qid, r.sha, r.sequence, r.attempts, q.agent "
            "FROM records r JOIN requests q ON q.id = r.request_id "
            "WHERE r.state='queued' ORDER BY q.created, r.request_id, r.idx"
        )

    def mark(self, keys: Sequence[tuple[str, int]], state: str, add_attempt: bool = False) -> None:
        with self._txn() as db:
            db.executemany(
                f"UPDATE records SET state=?{', attempts=attempts+1' if add_attempt else ''} "
                "WHERE request_id=? AND idx=?",
                [(state, rid, idx) for rid, idx in keys],
            )

    def finish_record(
        self,
        request_id: str,
        idx: int,
        status: str,
        error: str = "",
        summary: str | None = None,
        rule_set: str = "",
        software: str = "",
        cached: bool = False,
    ) -> None:
        """Record a verdict. The sequence text is dropped: it is no longer needed."""
        with self._txn() as db:
            db.execute(
                "UPDATE records SET state='done', status=?, error=?, summary=?, rule_set=?, software=?, "
                "cached=?, sequence='' WHERE request_id=? AND idx=?",
                (status, error, summary, rule_set, software, int(cached), request_id, idx),
            )

    def complete_if_done(self, request_id: str, now: float) -> bool:
        with self._txn() as db:
            cursor = db.execute(
                "UPDATE requests SET state='complete', finished=? WHERE id=? AND state!='complete' "
                "AND NOT EXISTS (SELECT 1 FROM records WHERE request_id=? AND state!='done')",
                (now, request_id, request_id),
            )
            return cursor.rowcount > 0

    def recover(self, now: float, message: str) -> list[str]:
        """After a restart, records still marked in flight are failed (never resubmitted blindly)."""
        stuck = self._rows("SELECT DISTINCT request_id FROM records WHERE state='inflight'")
        ids = [r["request_id"] for r in stuck]
        with self._txn() as db:
            db.execute(
                "UPDATE records SET state='done', status='error', error=?, sequence='' WHERE state='inflight'",
                (message,),
            )
        for request_id in ids:
            self.complete_if_done(request_id, now)
        return ids

    def prune(self, cutoff: float) -> int:
        with self._txn() as db:
            old = [
                r["id"]
                for r in db.execute(
                    "SELECT id FROM requests WHERE state='complete' AND finished < ?", (cutoff,)
                ).fetchall()
            ]
            for request_id in old:
                db.execute("DELETE FROM records WHERE request_id=?", (request_id,))
                db.execute("DELETE FROM requests WHERE id=?", (request_id,))
            return len(old)

    # -- cache and meta ----------------------------------------------------------------------------

    def cache_get(self, sha: str) -> Row | None:
        return self._one("SELECT * FROM cache WHERE sha=?", (sha,))

    def cache_put(
        self, sha: str, status: str, summary: str, rule_set: str, software: str, now: float
    ) -> None:
        with self._txn() as db:
            db.execute(
                "INSERT OR REPLACE INTO cache VALUES (?,?,?,?,?,?)",
                (sha, status, summary, rule_set, software, now),
            )

    def meta_get(self, key: str) -> str | None:
        row = self._one("SELECT value FROM meta WHERE key=?", (key,))
        return row["value"] if row else None

    def meta_set(self, key: str, value: str) -> None:
        with self._txn() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))
