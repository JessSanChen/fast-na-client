"""The gateway's logic, independent of HTTP.

Agents call ``submit`` / ``get`` / ``delete``; one worker calls ``process_once`` in a loop. All traffic to
FAST-NA goes through one ``FastNAClient``, so the account sees one orderly caller: calls are spaced, work from
different agents is combined into shared requests, identical sequences are screened once, and agents poll the
gateway (cheap) instead of FAST-NA (rate limited).

Failures never look like a clean result. If a sequence cannot be screened, the agent gets ``status: "error"``
with a reason, exactly as FAST-NA reports a sequence it could not screen.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastna_client import (
    FastNAClient,
    FastNAError,
    InvalidInputError,
    QuerySequence,
    RateLimitedError,
    ServerError,
    SubmissionStateUnknown,
)

from .audit import AuditLog
from .config import Config
from .store import Rejected, Row, Store

log = logging.getLogger("fastna_gateway")

AGENT_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
IN_PROGRESS = "still processing file"  # what FAST-NA itself reports (HTTP 202) for a running scan


class GatewayError(Exception):
    """An error to report to the agent: HTTP ``status`` and a readable ``detail``."""

    def __init__(self, status: int, detail: Any):
        super().__init__(str(detail))
        self.status = status
        self.detail = detail


def normalise(sequence: str) -> str:
    return "".join(sequence.split()).upper()


def sequence_sha256(sequence: str) -> str:
    return hashlib.sha256(normalise(sequence).encode()).hexdigest()


@dataclass
class _Group:
    """Records in one batch that share a sequence: sent upstream once, answered for all."""

    sha: str
    sequence: str
    members: list[Row]


class Gateway:
    def __init__(
        self,
        config: Config,
        upstream: FastNAClient,
        store: Store,
        audit: AuditLog,
        clock: Callable[[], float] = time.time,
    ):
        self.config = config
        self.upstream = upstream
        self.store = store
        self.audit = audit
        self.clock = clock
        self._plan_bases: int | None = None
        self._weekly_remaining: int | None = None
        self._plan_loaded_at = float("-inf")
        self._rotation = 0
        recovered = store.recover(
            clock(), "gateway restarted while screening this request; submit it again"
        )
        if recovered:
            audit.write("recovered", requests=recovered)

    # -- agent-facing ------------------------------------------------------------------------------

    def submit(self, agent: str, payload: Any) -> str:
        records = self._validate(payload)
        request_id = str(uuid.uuid4())
        rows = [(qid, sequence_sha256(seq), seq) for qid, seq in records]
        limits = self.config.limits
        try:
            self.store.add_request(
                request_id,
                agent,
                rows,
                self.clock(),
                limits.max_requests_per_agent,
                limits.max_pending_per_agent,
            )
        except Rejected as exc:
            self.audit.write("rejected", agent=agent, status=exc.status, detail=exc.detail)
            raise GatewayError(exc.status, exc.detail) from exc
        self.audit.write(
            "submit",
            agent=agent,
            request_id=request_id,
            sequences=len(rows),
            bases=sum(len(seq) for _, _, seq in rows),
            records=[
                {"id": q, "sha256": s, **({"sequence": seq} if self.config.log_sequences else {})}
                for q, s, seq in rows
            ],
        )
        self._apply_cache(request_id, agent)
        return request_id

    def get(self, agent: str, request_id: str) -> tuple[int, dict[str, Any]]:
        request = self._owned(agent, request_id)
        if request["state"] != "complete":
            return 202, {"request_id": request_id, "status": IN_PROGRESS}
        return 200, self._result_body(request_id)

    def delete(self, agent: str, request_id: str) -> None:
        self._owned(agent, request_id)
        self.store.delete_request(request_id)

    def ready(self, agent: str) -> list[str]:
        """Finished requests of THIS agent only, so even a client that lists "everything" sees only its own."""
        return self.store.ready_ids(agent)

    def usage(self, agent: str) -> dict[str, Any]:
        used = self.store.agent_usage(agent)
        limits = self.config.limits
        scans: dict[str, Any] = {}
        if limits.max_requests_per_agent is not None:
            scans["per-agent"] = {
                "limit": limits.max_requests_per_agent,
                "used": used["requests_total"],
            }
        return {
            "plan": "gateway",
            "scans": scans,
            "sequences": {"per-request": {"limit": limits.max_sequences_per_request}},
            "bases": {"per-request": {"limit": self._max_bases()}},
        }

    def health(self) -> dict[str, Any]:
        return {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
            "status": "running",
            "database": "connected",
            "queue": self.store.counts(),
        }

    # -- validation --------------------------------------------------------------------------------

    def _max_bases(self) -> int | None:
        caps = [
            c for c in (self.config.limits.max_bases_per_request, self._plan_bases) if c is not None
        ]
        return min(caps) if caps else None

    def _validate(self, payload: Any) -> list[tuple[str, str]]:
        limits = self.config.limits
        if not isinstance(payload, list) or not payload:
            raise GatewayError(422, "body must be a non-empty JSON list of {id, sequence} objects")
        records: list[tuple[str, str]] = []
        for item in payload:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or not isinstance(item.get("sequence"), str)
            ):
                raise GatewayError(
                    422, "every item must be an object with a string id and a string sequence"
                )
            if not item["id"] or not normalise(item["sequence"]):
                raise GatewayError(422, "ids and sequences must not be empty")
            records.append((item["id"], item["sequence"]))
        if len({qid for qid, _ in records}) != len(records):
            raise GatewayError(422, "sequence ids must be unique within a request")
        if len(records) > limits.max_sequences_per_request:
            raise GatewayError(
                422,
                f"request has {len(records)} sequences; the limit is {limits.max_sequences_per_request} per request. "
                "Screen only the sequences you are working with, in several requests if needed.",
            )
        bases = sum(len(normalise(seq)) for _, seq in records)
        cap = self._max_bases()
        if cap is not None and bases > cap:
            raise GatewayError(
                422,
                f"request has {bases:,} bases; the limit is {cap:,} per request. "
                "Screen genes or fragments, not whole genomes or libraries.",
            )
        return records

    def _owned(self, agent: str, request_id: str) -> Row:
        request = self.store.get_request(request_id)
        if (
            request is None or request["agent"] != agent
        ):  # same answer either way: no peeking at others' ids
            raise GatewayError(404, f"Request could not be found: {request_id}")
        return request

    # -- results -----------------------------------------------------------------------------------

    def _result_body(self, request_id: str) -> dict[str, Any]:
        records = self.store.get_records(request_id)
        summaries: list[dict[str, Any]] = []
        for rec in records:
            summary = json.loads(rec["summary"]) if rec["summary"] else {}
            summary.update(
                query_id=rec["qid"],
                status=rec["status"] or "error",
                error_message=rec["error"] or summary.get("error_message", ""),
            )
            summary.setdefault("cluster_match_regions", [])
            summaries.append(summary)
        screened = [r for r in records if r["status"] in ("match", "no match")]
        failed = len(screened) == 0
        versioned = next((r for r in screened if r["rule_set"]), None)
        return {
            "request_id": request_id,
            "status": "complete",
            "results": {
                "error_message": (records[0]["error"] if failed and records else ""),
                "query_summaries": summaries,
                "rule_set_version": versioned["rule_set"] if versioned else "",
                "software_version": versioned["software"] if versioned else "",
                "status": "error" if failed else "completed",
            },
        }

    def _cache_fresh(self, entry: Row | None) -> bool:
        if entry is None:
            return False
        if self.clock() - entry["stored"] > self.config.cache_ttl_seconds:
            return False
        latest = self.store.meta_get("latest_rule_set")
        return latest is None or entry["rule_set"] == latest

    def _apply_cache(self, request_id: str, agent: str) -> None:
        for rec in self.store.get_records(request_id):
            entry = self.store.cache_get(rec["sha"])
            if self._cache_fresh(entry):
                self.store.finish_record(
                    request_id,
                    rec["idx"],
                    entry["status"],
                    "",
                    entry["summary"],
                    entry["rule_set"],
                    entry["software"],
                    True,
                )
                self._audit_verdict(
                    agent,
                    request_id,
                    rec["qid"],
                    rec["sha"],
                    len(rec["sequence"]),
                    entry["status"],
                    True,
                    entry["rule_set"],
                )
        self.store.complete_if_done(request_id, self.clock())

    def _audit_verdict(
        self, agent, request_id, qid, sha, length, status, cached, rule_set, error=""
    ) -> None:
        self.audit.write(
            "verdict", agent=agent, request_id=request_id, query_id=qid, sha256=sha, length=length,
            status=status, cached=cached, rule_set=rule_set, error=error,
        )  # fmt: skip

    # -- worker ------------------------------------------------------------------------------------

    def _ensure_plan(self) -> bool:
        if (
            self._weekly_remaining is not None
            and self.clock() - self._plan_loaded_at < self.config.plan_refresh_seconds
        ):
            return True
        try:
            report = self.upstream.usage()
        except FastNAError as exc:
            log.warning("cannot read upstream plan: %s", exc)
            return self._weekly_remaining is not None
        bases = report.find("bases", "per-request")
        weekly = report.find("sequences", "weekly")
        self._plan_bases = bases.limit if bases else self._plan_bases
        self._weekly_remaining = weekly.remaining if weekly else self._weekly_remaining
        self._plan_loaded_at = self.clock()
        return self._weekly_remaining is not None

    def refresh_plan(self) -> bool:
        """Read the upstream plan now (call at startup). False if it could not be read."""
        self._plan_loaded_at = float("-inf")
        return self._ensure_plan()

    def _pick(self, queued: list[Row]) -> list[_Group]:
        """Fair batch: one record at a time from each agent in turn, identical sequences merged."""
        by_agent: dict[str, deque[Row]] = defaultdict(deque)
        for row in queued:
            by_agent[row["agent"]].append(row)
        agents = sorted(by_agent)
        agents = agents[self._rotation % len(agents) :] + agents[: self._rotation % len(agents)]
        self._rotation += 1
        max_seqs = self.config.upstream_max_sequences_per_request
        max_bases = self._plan_bases
        groups: dict[str, _Group] = {}
        bases = 0
        progressed = True
        while progressed:
            progressed = False
            for agent in agents:
                queue = by_agent[agent]
                if not queue:
                    continue
                row = queue[0]
                group = groups.get(row["sha"])
                if group is None:
                    size = len(normalise(row["sequence"]))
                    if len(groups) >= max_seqs or (
                        max_bases is not None and bases + size > max_bases
                    ):
                        continue
                    group = groups[row["sha"]] = _Group(row["sha"], row["sequence"], [])
                    bases += size
                group.members.append(queue.popleft())
                progressed = True
        return list(groups.values())

    def process_once(self) -> bool:
        """Screen one batch. Returns False when there was nothing to do."""
        self.store.prune(self.clock() - self.config.retention_seconds)
        queued = self.store.queued_records()
        if not queued:
            return False
        if not self._ensure_plan():
            self._plan_unknown(queued)
            return True
        if self._plan_bases is not None:
            oversize = [r for r in queued if len(normalise(r["sequence"])) > self._plan_bases]
            if oversize:  # can never fit in a request: fail it, do not spin on it
                self._fail(
                    oversize,
                    f"sequence is longer than the plan's limit of {self._plan_bases:,} bases per request",
                )
                queued = [r for r in queued if r not in oversize]
                if not queued:
                    return True
        groups = self._pick(queued)
        allowed = max((self._weekly_remaining or 0) - self.config.weekly_reserve, 0)
        if len(groups) > allowed:
            for group in groups[allowed:]:
                self._fail(
                    group.members,
                    "gateway budget: the weekly sequence allowance (minus its reserve) is used up",
                )
            groups = groups[:allowed]
        if not groups:
            return True
        members = [m for g in groups for m in g.members]
        self.store.mark([(m["request_id"], m["idx"]) for m in members], "inflight")
        records = [QuerySequence(f"g{i}", g.sequence) for i, g in enumerate(groups)]
        self.audit.write(
            "batch",
            records=len(records),
            members=len(members),
            agents=sorted({m["agent"] for m in members}),
        )
        try:
            result = self.upstream.scan(
                records, timeout=self.config.scan_timeout, archive_dir=self.config.archive_dir
            )
        except InvalidInputError as exc:
            self._after_rejection(groups, records, exc)
        except SubmissionStateUnknown as exc:
            self._fail(members, f"upstream submission state unknown, may have used quota: {exc}")
        except (RateLimitedError, ServerError) as exc:
            self._fail(members, f"upstream unavailable: {exc}", transient=True)
        except FastNAError as exc:
            self._fail(members, f"upstream error: {exc}")
        else:
            self._after_success(groups, records, result)
        return True

    def _plan_unknown(self, queued: list[Row]) -> None:
        self._fail([r for r in queued], "gateway cannot read the upstream plan", transient=True)

    def _fail(self, members: list[Row], message: str, transient: bool = False) -> None:
        touched: dict[str, str] = {}
        requeue: list[tuple[str, int]] = []
        for m in members:
            if transient and m["attempts"] + 1 < self.config.max_attempts:
                requeue.append((m["request_id"], m["idx"]))
                continue
            self.store.finish_record(m["request_id"], m["idx"], "error", message)
            self._audit_verdict(
                m["agent"], m["request_id"], m["qid"], m["sha"], 0, "error", False, "", message
            )
            touched[m["request_id"]] = m["agent"]
        if requeue:
            self.store.mark(requeue, "queued", add_attempt=True)
        for request_id in touched:
            self.store.complete_if_done(request_id, self.clock())

    def _after_rejection(
        self, groups: list[_Group], records: list[QuerySequence], exc: InvalidInputError
    ) -> None:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        bad = {rid for rid in detail if rid in {r.id for r in records}}
        if not bad:
            self._fail(
                [m for g in groups for m in g.members], f"upstream rejected the batch: {exc.detail}"
            )
            return
        good: list[tuple[str, int]] = []
        for i, group in enumerate(groups):
            if f"g{i}" in bad:
                self._fail(group.members, "invalid input: " + "; ".join(map(str, detail[f"g{i}"])))
            else:
                good += [(m["request_id"], m["idx"]) for m in group.members]
        self.store.mark(good, "queued")  # innocent bystanders go again in the next batch

    def _after_success(
        self, groups: list[_Group], records: list[QuerySequence], result: Any
    ) -> None:
        now = self.clock()
        by_id = {v.query_id: v for v in result.verdicts}
        usage = self.upstream.last_usage
        weekly = usage.find("sequences", "weekly") if usage else None
        self._weekly_remaining = (
            weekly.remaining
            if weekly and weekly.remaining is not None
            else max((self._weekly_remaining or 0) - len(records), 0)
        )
        if result.rule_set_version:
            self.store.meta_set("latest_rule_set", result.rule_set_version)
        touched: set[str] = set()
        for i, group in enumerate(groups):
            verdict = by_id.get(f"g{i}")
            if verdict is None or result.results_status != "completed":
                self._fail(
                    group.members,
                    result.error_message or "upstream returned no verdict for this sequence",
                )
                continue
            summary = json.dumps(verdict.raw)
            screened = verdict.status in ("match", "no match")
            if screened:
                self.store.cache_put(
                    group.sha,
                    verdict.status,
                    summary,
                    result.rule_set_version or "",
                    result.software_version or "",
                    now,
                )
            for m in group.members:
                self.store.finish_record(
                    m["request_id"], m["idx"], verdict.status, verdict.error_message, summary,
                    result.rule_set_version or "", result.software_version or "", False,
                )  # fmt: skip
                self._audit_verdict(
                    m["agent"], m["request_id"], m["qid"], m["sha"], len(normalise(group.sequence)),
                    verdict.status, False, result.rule_set_version or "", verdict.error_message,
                )  # fmt: skip
                touched.add(m["request_id"])
        for request_id in touched:
            self.store.complete_if_done(request_id, now)
