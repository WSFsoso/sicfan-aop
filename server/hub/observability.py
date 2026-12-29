"""Structured logging, request IDs and client address helpers.

Every HTTP response carries an ``X-Request-ID`` header (an inbound value is
kept when it is well formed, otherwise a fresh id is generated) and every
request produces exactly one JSON line on the ``aop.access`` logger.  Log
lines never contain query strings, request bodies, tickets, tokens or cookies.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from hub import metrics as _metrics

_ACCESS_LOGGER = logging.getLogger("aop.access")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_configured = False


class JsonLogFormatter(logging.Formatter):
    """Render records as single-line JSON suitable for journald / log shippers."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        extra = getattr(record, "aop", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["error"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def configure_logging() -> None:
    """Install the JSON handler on the access logger (idempotent)."""
    global _configured
    if _configured:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonLogFormatter())
    _ACCESS_LOGGER.addHandler(handler)
    _ACCESS_LOGGER.setLevel(logging.INFO)
    _ACCESS_LOGGER.propagate = False
    _configured = True


def log_event(event: str, **fields: Any) -> None:
    """Emit one structured log record via the ``aop.access`` logger."""
    _ACCESS_LOGGER.info(event, extra={"aop": fields})


def normalize_request_id(value: str | None) -> str:
    candidate = (value or "").strip()
    if candidate and _REQUEST_ID_RE.match(candidate):
        return candidate
    return uuid.uuid4().hex


def client_ip_from_scope(scope: Scope) -> str:
    """Best-effort client address.

    ``X-Forwarded-For`` is honoured only when the direct peer is loopback /
    local proxy (Caddy or the in-process gateway), so a remote client cannot
    spoof its address by sending the header through the reverse proxy.
    """
    client = scope.get("client")
    peer = client[0] if client else ""
    if peer in {"127.0.0.1", "::1", "testclient"}:
        forwarded = Headers(scope=scope).get("x-forwarded-for", "")
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return peer or "unknown"


def client_ip(request: Any) -> str:
    """Client address for a Starlette / FastAPI request object."""
    return client_ip_from_scope(request.scope)


class RequestContextMiddleware:
    """Pure-ASGI middleware: request id on the response + one access log line."""

    def __init__(self, app: ASGIApp, service: str = "hub") -> None:
        self.app = app
        self.service = service

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        request_id = normalize_request_id(Headers(scope=scope).get("x-request-id"))
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        status_code = 500
        started = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - started
            duration_ms = round(elapsed * 1000.0, 1)
            method = scope.get("method", "")
            path = scope.get("path") or ""
            _metrics.observe_request(
                self.service, str(method), status_code, elapsed
            )
            if path != "/healthz":
                log_event(
                    "http.request",
                    request_id=request_id,
                    service=self.service,
                    method=method,
                    path=path,
                    status=status_code,
                    duration_ms=duration_ms,
                    client_ip=client_ip_from_scope(scope),
                    host=(Headers(scope=scope).get("host") or "")[:255],
                )
