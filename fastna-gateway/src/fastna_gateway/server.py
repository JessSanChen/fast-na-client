"""HTTP front end: the same paths, headers and reply shapes as FAST-NA Cloud, so existing clients only need a
different base URL.

Login: ``x-account-id`` is the agent's name (anything matching [A-Za-z0-9_.-]{1,64}); ``x-api-key`` is one of the
gateway tokens. The real FAST-NA key never leaves the gateway.

The gateway does not send an ``X-Service-Usage`` header: the example clients parse it with code that breaks on the
newer usage format, and they simply log "no usage information" when it is absent.
"""

from __future__ import annotations

import hmac
import json
import logging
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from .config import Config
from .service import AGENT_PATTERN, Gateway, GatewayError

log = logging.getLogger("fastna_gateway")
REQUEST_ID = re.compile(r"^/api/([A-Za-z0-9_-]{1,128})$")


def make_server(gateway: Gateway, config: Config) -> ThreadingHTTPServer:
    tokens = [t.encode() for t in config.tokens]

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "fastna-gateway"

        def log_message(
            self, format: str, *args: Any
        ) -> None:  # the audit log is the record; no access log
            pass

        # -- plumbing ----------------------------------------------------------------------------
        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

        def _send(self, status: int, body: Any = None) -> None:
            payload = b"" if body is None or status == 204 else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _agent(self) -> str:
            agent, key = self.headers.get("x-account-id"), self.headers.get("x-api-key")
            if not agent or not key:
                raise GatewayError(400, "Missing required headers x-account-id and/or x-api-key")
            known = [hmac.compare_digest(key.encode(), t) for t in tokens]  # no early exit
            if not any(known) or not AGENT_PATTERN.match(agent):
                raise GatewayError(401, "Invalid Account ID / API key pair")
            return agent

        def _json_body(self) -> Any:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise GatewayError(400, "bad Content-Length") from None
            if length > config.max_body_bytes:
                self.close_connection = True
                raise GatewayError(413, f"body larger than {config.max_body_bytes} bytes")
            raw = self.rfile.read(length) if length else b""
            try:
                return json.loads(raw)
            except ValueError:
                raise GatewayError(422, "body is not valid JSON") from None

        def _handle(self, method: str) -> None:
            try:
                status, body = self._route(method)
            except GatewayError as exc:
                status, body = exc.status, {"detail": exc.detail}
            except Exception:
                log.exception("unhandled error")
                status, body = 500, {"detail": "internal error"}
            self._send(status, body)

        def _route(self, method: str) -> tuple[int, Any]:
            path = urlsplit(self.path).path
            if not path.startswith(config.prefix):
                raise GatewayError(404, "Not Found")
            rest = (
                re.sub(r"/{2,}", "/", path[len(config.prefix) :]).rstrip("/") or "/"
            )  # the real service tolerates "//"
            if rest == "/health" and method == "GET":
                return 200, gateway.health()
            agent = self._agent()
            if rest == "/" and method == "GET":
                return 200, {"service": "fastna-gateway", "agent": agent}
            if rest == "/api" and method == "POST":
                return 201, {
                    "request_id": gateway.submit(agent, self._json_body()),
                    "status": "uploaded",
                }
            if rest == "/api" and method == "GET":
                return 200, gateway.ready(agent)
            if rest == "/api/usage" and method == "GET":
                return 200, gateway.usage(agent)
            if rest == "/api/status" and method == "GET":
                return 200, "running"
            match = REQUEST_ID.match(rest)
            if match and method == "GET":
                return gateway.get(agent, match.group(1))
            if match and method == "DELETE":
                gateway.delete(agent, match.group(1))
                return 204, None
            raise GatewayError(
                404 if not match else 405, "Not Found" if not match else "Method Not Allowed"
            )

    server = ThreadingHTTPServer((config.host, config.port), Handler)
    server.daemon_threads = True
    return server
