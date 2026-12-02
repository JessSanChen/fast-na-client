"""``fastna-gateway serve | token | check``."""

from __future__ import annotations

import argparse
import logging
import os
import secrets
import sys
from collections.abc import Sequence

from fastna_client import ConfigError as ClientConfigError
from fastna_client import FastNAClient

from .audit import AuditLog
from .config import Config, ConfigError, load_config
from .server import make_server
from .service import Gateway
from .store import Store
from .worker import Worker


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fastna-gateway", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the gateway")
    serve.add_argument("--config", help="TOML config file")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.add_argument(
        "--fake-upstream",
        action="store_true",
        help="use the built-in fake FAST-NA instead of the real service: no key, no quota, for trying things out",
    )
    commands.add_parser("token", help="print a new random token for an agent group")
    check = commands.add_parser("check", help="validate a config file")
    check.add_argument("--config", required=True)
    return parser


def _upstream(config: Config, fake: bool) -> FastNAClient:
    if fake:
        from fastna_client.testing import FakeFastNA

        return FakeFastNA().new_client(min_interval=config.upstream_min_interval)
    return FastNAClient(base_url=config.upstream_url, min_interval=config.upstream_min_interval)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.command == "token":
        print(secrets.token_urlsafe(24))
        return 0
    try:
        config = load_config(getattr(args, "config", None), os.environ)
        if args.command == "check":
            print(
                f"config ok: {len(config.tokens)} token(s), listening on {config.host}:{config.port}{config.prefix}"
            )
            return 0
        if args.host or args.port:
            from dataclasses import replace

            config = replace(config, host=args.host or config.host, port=args.port or config.port)
        upstream = _upstream(config, args.fake_upstream)
    except (ConfigError, ClientConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    gateway = Gateway(config, upstream, Store(config.db_path), AuditLog(config.audit_log))
    if not gateway.refresh_plan():
        logging.warning("could not read the upstream plan yet; will retry")
    worker = Worker(gateway)
    worker.start()
    server = make_server(gateway, config)
    logging.info("gateway listening on http://%s:%s%s (upstream: %s)", config.host, server.server_address[1],
                 config.prefix, "FAKE" if args.fake_upstream else config.upstream_url)  # fmt: skip
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logging.info("shutting down")
    finally:
        server.shutdown()
        worker.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
