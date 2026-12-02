"""Gateway configuration (TOML). Upstream credentials come from the environment, never from the file."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from fastna_client import DEFAULT_BASE_URL


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Limits:
    """What one agent may do. Enforced in code, with messages an agent can read."""

    max_sequences_per_request: int = 20
    max_bases_per_request: int | None = None  # None: use whatever the upstream plan allows
    max_requests_per_agent: int | None = 20  # lifetime, counted even after results are deleted
    max_pending_per_agent: int = 1  # requests an agent may have waiting at once


@dataclass(frozen=True)
class Config:
    tokens: tuple[str, ...] = ()
    host: str = "127.0.0.1"
    port: int = 8080
    prefix: str = "/scan"
    upstream_url: str = DEFAULT_BASE_URL
    upstream_min_interval: float = 5.0
    upstream_max_sequences_per_request: int = 20
    weekly_reserve: int = 10  # upstream sequences never spent
    scan_timeout: float = 300.0
    max_attempts: int = 2  # for transient upstream trouble
    plan_refresh_seconds: float = 600.0
    cache_ttl_seconds: float = 86400.0
    retention_seconds: float = 86400.0  # finished results nobody deleted are removed after this
    db_path: str = "gateway.sqlite3"
    audit_log: str = "gateway-audit.jsonl"
    log_sequences: bool = False
    archive_dir: str | None = None
    max_body_bytes: int = 1_000_000
    limits: Limits = Limits()


def _prefix(value: str) -> str:
    value = value.strip()
    return "" if value in ("", "/") else "/" + value.strip("/")


def load_config(path: str | Path | None, environ: Mapping[str, str]) -> Config:
    data: dict = {}
    if path:
        try:
            data = tomllib.loads(Path(path).read_text(encoding="utf8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"cannot read config {path}: {exc}") from exc
    server, upstream = data.get("server", {}), data.get("upstream", {})
    storage, limits, auth = data.get("storage", {}), data.get("limits", {}), data.get("auth", {})
    tokens = list(auth.get("tokens", []))
    tokens += [t.strip() for t in environ.get("GATEWAY_TOKENS", "").split(",") if t.strip()]
    if not tokens:
        raise ConfigError(
            "no tokens: set [auth] tokens in the config or GATEWAY_TOKENS in the environment"
        )
    if any(len(t) < 16 for t in tokens):
        raise ConfigError("every token must be at least 16 characters (use `fastna-gateway token`)")
    defaults = Config()
    try:
        return Config(
            tokens=tuple(tokens),
            host=server.get("host", defaults.host),
            port=int(server.get("port", defaults.port)),
            prefix=_prefix(server.get("prefix", defaults.prefix)),
            upstream_url=upstream.get("url", defaults.upstream_url),
            upstream_min_interval=float(
                upstream.get("min_interval", defaults.upstream_min_interval)
            ),
            upstream_max_sequences_per_request=int(
                upstream.get(
                    "max_sequences_per_request", defaults.upstream_max_sequences_per_request
                )
            ),
            weekly_reserve=int(upstream.get("weekly_reserve", defaults.weekly_reserve)),
            scan_timeout=float(upstream.get("scan_timeout", defaults.scan_timeout)),
            max_attempts=int(upstream.get("max_attempts", defaults.max_attempts)),
            archive_dir=upstream.get("archive_dir"),
            cache_ttl_seconds=float(storage.get("cache_ttl_seconds", defaults.cache_ttl_seconds)),
            retention_seconds=float(storage.get("retention_seconds", defaults.retention_seconds)),
            db_path=storage.get("db", defaults.db_path),
            audit_log=storage.get("audit_log", defaults.audit_log),
            log_sequences=bool(storage.get("log_sequences", defaults.log_sequences)),
            limits=Limits(
                max_sequences_per_request=int(limits.get("max_sequences_per_request", 20)),
                max_bases_per_request=limits.get("max_bases_per_request"),
                max_requests_per_agent=limits.get("max_requests_per_agent", 20),
                max_pending_per_agent=int(limits.get("max_pending_per_agent", 1)),
            ),
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"bad value in config: {exc}") from exc
