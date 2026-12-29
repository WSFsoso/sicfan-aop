from __future__ import annotations

import asyncio
import socket
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from sqlalchemy import select
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from hub.config import Settings, get_settings
from hub.database import SessionLocal
from hub.models import WorkspaceInstance
from hub.metrics import observe_rate_limit
from hub.observability import RequestContextMiddleware, client_ip as request_client_ip, log_event
from hub.rate_limit import allow_launch_request
from hub.supervisor import DshSupervisor, DshSupervisorError, get_supervisor
from hub.workspace_secrets import WorkspaceSecretError, decrypt_secret
from hub.workspace_tickets import consume_ticket, record_workspace_audit

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}
NO_STORE_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def _plain(status_code: int, message: str) -> PlainTextResponse:
    return PlainTextResponse(message, status_code=status_code, headers=NO_STORE_HEADERS)


def _is_https(public_url: str, headers: Any = None) -> bool:
    try:
        if urlsplit(public_url or "").scheme.lower() == "https":
            return True
    except ValueError:
        pass
    if headers is not None:
        forwarded = (headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if forwarded == "https":
            return True
    return False


def _secure_cookie(cookie: str, *, secure: bool) -> str:
    if not secure:
        return cookie
    parts = [part.strip() for part in cookie.split(";") if part.strip()]
    if any(part.lower() == "secure" for part in parts[1:]):
        return cookie
    return f"{cookie}; Secure"


class WorkspaceGateway:
    """Controlled per-user launch service and local DSH reverse proxy.

    - `/aop-launch?ticket=...` validates and consumes a one-time AOP ticket,
      exchanges the DSH startup token server-side, captures DSH `Set-Cookie`
      and answers 303 to `/` with only the DSH session cookie.
    - Every other path is proxied to the user's private DSH listener after the
      public Host has been mapped to exactly one workspace instance.
    """

    def __init__(
        self,
        supervisor: DshSupervisor | None = None,
        workspace_id: str | None = None,
    ):
        self._supervisor = supervisor
        # Port-direct mode: a listener bound to one workspace still resolves it
        # through its persisted host so the Host/Origin fence stays enforced.
        self._workspace_id = workspace_id

    @property
    def supervisor(self) -> DshSupervisor:
        return self._supervisor or get_supervisor()

    @property
    def settings(self) -> Settings:
        if self._supervisor is not None:
            return self._supervisor.settings
        return get_settings()

    def _find_instance(self, host: str) -> WorkspaceInstance | None:
        normalized = (host or "").strip().lower()
        if not normalized:
            return None
        with SessionLocal() as db:
            if self._workspace_id:
                instance = db.get(WorkspaceInstance, self._workspace_id)
                if instance is None or (instance.host or "").strip().lower() != normalized:
                    return None
                return instance
            return db.scalar(
                select(WorkspaceInstance).where(WorkspaceInstance.host == normalized)
            )

    def _audit_outcome(self, action: str, user_id: str, workspace_id: str, metadata: dict[str, Any]) -> None:
        try:
            with SessionLocal() as db:
                record_workspace_audit(
                    db,
                    action,
                    actor_type="gateway",
                    actor_id=user_id,
                    target_id=workspace_id,
                    metadata=metadata,
                )
                db.commit()
        except Exception:
            pass

    async def aop_launch(self, request: Request) -> Response:
        settings = self.settings
        allowed, wait = allow_launch_request(settings, request_client_ip(request))
        if not allowed:
            observe_rate_limit("launch")
            response = _plain(429, "Too many launch attempts")
            response.headers["Retry-After"] = str(wait)
            self._audit_outcome("workspace.launch.rejected", "", "", {"reason": "rate_limited"})
            return response
        host = (request.headers.get("host") or "").strip().lower()
        tickets = request.query_params.getlist("ticket")
        if len(tickets) != 1 or not tickets[0] or len(tickets[0]) > 512:
            return _plain(400, "Invalid launch request")
        expected_host = host
        if self._workspace_id:
            bound = self._find_instance(host)
            if bound is None:
                return _plain(404, "Unknown workspace host")
            expected_host = (bound.host or host).strip().lower()
        with SessionLocal() as db:
            consumed = consume_ticket(self.settings, db, tickets[0], expected_host)
        if not consumed.ok or not consumed.user_id or not consumed.workspace_id:
            return _plain(401, "Launch link is invalid or expired")

        try:
            info = await run_in_threadpool(self.supervisor.ensure_running, consumed.user_id)
        except DshSupervisorError:
            self._audit_outcome(
                "workspace.launch.failed",
                consumed.user_id,
                consumed.workspace_id,
                {"reason": "workspace_unavailable", "host": host},
            )
            return _plain(503, "DSH workspace is unavailable")

        with SessionLocal() as db:
            instance = db.get(WorkspaceInstance, consumed.workspace_id)
            if instance is None or not instance.token_encrypted or not instance.internal_port:
                self._audit_outcome(
                    "workspace.launch.failed",
                    consumed.user_id,
                    consumed.workspace_id,
                    {"reason": "token_unavailable", "host": host},
                )
                return _plain(503, "DSH workspace is unavailable")
            try:
                token = decrypt_secret(self.settings, instance.token_encrypted)
            except WorkspaceSecretError:
                self._audit_outcome(
                    "workspace.launch.failed",
                    consumed.user_id,
                    consumed.workspace_id,
                    {"reason": "secret_unavailable", "host": host},
                )
                return _plain(503, "DSH workspace is unavailable")
            port = int(instance.internal_port)
            parsed = urlsplit(instance.public_url or "")
            public_netloc = parsed.netloc
            secure_cookie = _is_https(instance.public_url or "", request.headers)

        exchange_url = f"http://127.0.0.1:{port}/?token={quote(token, safe='')}"
        exchange_headers = {
            "Host": public_netloc,
            "Accept": "text/html,application/xhtml+xml",
            "X-Forwarded-Proto": parsed.scheme or "http",
            "X-Forwarded-Host": public_netloc,
        }
        try:
            async with httpx.AsyncClient(follow_redirects=False, timeout=10.0) as client:
                upstream = await client.get(exchange_url, headers=exchange_headers)
        except httpx.HTTPError:
            self._audit_outcome(
                "workspace.launch.failed",
                consumed.user_id,
                consumed.workspace_id,
                {"reason": "upstream_unreachable", "host": host},
            )
            return _plain(502, "DSH workspace did not accept the launch")

        cookies = upstream.headers.get_list("set-cookie")
        if upstream.status_code >= 400 or not cookies:
            self._audit_outcome(
                "workspace.launch.failed",
                consumed.user_id,
                consumed.workspace_id,
                {"reason": "token_exchange_rejected", "status": upstream.status_code, "host": host},
            )
            return _plain(502, "DSH workspace did not accept the launch")

        response = RedirectResponse("/", status_code=303)
        for cookie in cookies:
            response.headers.append(
                "set-cookie", _secure_cookie(cookie, secure=secure_cookie)
            )
        if secure_cookie:
            response.headers["strict-transport-security"] = "max-age=31536000"
        for key, value in NO_STORE_HEADERS.items():
            response.headers[key] = value
        self._audit_outcome(
            "workspace.launch.succeeded",
            consumed.user_id,
            consumed.workspace_id,
            {
                "host": host,
                "token_version": info.get("token_version"),
                "cookies": len(cookies),
            },
        )
        self.supervisor.touch(consumed.user_id)
        return response

    async def proxy_http(self, request: Request) -> Response:
        host = (request.headers.get("host") or "").strip().lower()
        if any(key.lower() == "token" for key in request.query_params.keys()):
            return _plain(400, "Direct startup token access is not allowed")
        instance = self._find_instance(host)
        if instance is None:
            return _plain(404, "Unknown workspace host")
        user_id = instance.user_id
        public_url = instance.public_url or ""
        try:
            info = await run_in_threadpool(self.supervisor.ensure_running, user_id)
        except DshSupervisorError:
            return _plain(503, "DSH workspace is unavailable")
        self.supervisor.touch(user_id)
        port = info.get("internal_port")
        if not port:
            return _plain(503, "DSH workspace is unavailable")

        target = f"http://127.0.0.1:{port}{request.url.path}"
        if request.url.query:
            target = f"{target}?{request.url.query}"
        secure_cookie = _is_https(public_url, request.headers)
        forward_headers: list[tuple[str, str]] = []
        for key, value in request.headers.items():
            lower = key.lower()
            if lower in HOP_BY_HOP or lower in {
                "host",
                "content-length",
                "x-forwarded-proto",
                "x-forwarded-host",
            }:
                continue
            forward_headers.append((key, value))
        forward_headers.append(("host", host))
        forward_headers.append(
            ("x-forwarded-proto", "https" if secure_cookie else "http")
        )
        forward_headers.append(("x-forwarded-host", host))
        accept = (request.headers.get("accept") or "").lower()
        if request.method in {"GET", "HEAD"} and "text/event-stream" in accept:
            # SSE (DSH /plugins/events) is a long-lived stream: never buffer it
            # and do not apply a read timeout, or it turns into a 502 after 30s.
            return await self._stream_event_source(
                method=request.method,
                target=target,
                forward_headers=forward_headers,
                host=host,
                path=request.url.path,
                secure_cookie=secure_cookie,
                has_cookie=bool(request.headers.get("cookie")),
                cookie_headers=len(request.headers.getlist("cookie")),
            )
        body = await request.body()
        try:
            async with httpx.AsyncClient(follow_redirects=False, timeout=30.0) as client:
                upstream = await client.request(
                    request.method, target, headers=forward_headers, content=body
                )
        except httpx.HTTPError:
            return _plain(502, "DSH workspace is unreachable")

        response = Response(content=upstream.content, status_code=upstream.status_code)
        if upstream.status_code in (401, 403):
            # Diagnostics only: never log cookie values, just whether the browser sent any.
            log_event(
                "gateway.auth.rejected",
                host=host,
                path=request.url.path,
                status=upstream.status_code,
                has_cookie=bool(request.headers.get("cookie")),
                cookie_headers=len(request.headers.getlist("cookie")),
            )
        skip = HOP_BY_HOP | {"content-length", "content-encoding"}
        for key, value in upstream.headers.multi_items():
            if key.lower() in skip:
                continue
            if key.lower() == "set-cookie":
                value = _secure_cookie(value, secure=secure_cookie)
            response.headers.append(key, value)
        if secure_cookie:
            response.headers["strict-transport-security"] = "max-age=31536000"
        return response

    async def _stream_event_source(
        self,
        *,
        method: str,
        target: str,
        forward_headers: list[tuple[str, str]],
        host: str,
        path: str,
        secure_cookie: bool,
        has_cookie: bool,
        cookie_headers: int,
    ) -> Response:
        """Proxy a text/event-stream response chunk by chunk until either side closes."""
        client = httpx.AsyncClient(
            follow_redirects=False,
            timeout=httpx.Timeout(connect=10.0, read=None, write=30.0, pool=10.0),
        )
        try:
            upstream = await client.send(
                client.build_request(method, target, headers=forward_headers),
                stream=True,
            )
        except httpx.HTTPError:
            await client.aclose()
            return _plain(502, "DSH workspace is unreachable")

        if upstream.status_code in (401, 403):
            log_event(
                "gateway.auth.rejected",
                host=host,
                path=path,
                status=upstream.status_code,
                has_cookie=has_cookie,
                cookie_headers=cookie_headers,
            )

        async def chunks():
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            except httpx.HTTPError:
                pass
            finally:
                await upstream.aclose()
                await client.aclose()

        response = StreamingResponse(chunks(), status_code=upstream.status_code)
        skip = HOP_BY_HOP | {"content-length", "content-encoding"}
        for key, value in upstream.headers.multi_items():
            if key.lower() in skip:
                continue
            if key.lower() == "set-cookie":
                value = _secure_cookie(value, secure=secure_cookie)
            response.headers.append(key, value)
        if secure_cookie:
            response.headers["strict-transport-security"] = "max-age=31536000"
        response.headers.setdefault("cache-control", "no-cache")
        response.headers["x-accel-buffering"] = "no"
        return response

    async def proxy_websocket(self, websocket: WebSocket) -> None:
        host = (websocket.headers.get("host") or "").strip().lower()
        if any(key.lower() == "token" for key in websocket.query_params.keys()):
            await websocket.close(code=1008)
            return
        instance = self._find_instance(host)
        if instance is None:
            await websocket.close(code=1008)
            return
        user_id = instance.user_id
        try:
            info = await run_in_threadpool(self.supervisor.ensure_running, user_id)
        except DshSupervisorError:
            await websocket.close(code=1013)
            return
        self.supervisor.touch(user_id)
        port = info.get("internal_port")
        if not port:
            await websocket.close(code=1013)
            return

        target = f"ws://{host}{websocket.url.path}"
        if websocket.url.query:
            target = f"{target}?{websocket.url.query}"
        headers: dict[str, str] = {}
        for key, value in websocket.headers.items():
            lower = key.lower()
            if lower in HOP_BY_HOP or lower.startswith("sec-websocket-"):
                continue
            if lower == "host":
                continue
            headers[key] = value
        subprotocols = websocket.scope.get("subprotocols") or []

        from websockets.asyncio.client import connect as ws_connect

        try:
            upstream_sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        except OSError:
            await websocket.close(code=1013)
            return
        try:
            # Connect TCP to the loopback listener but keep the public Host in
            # the handshake URI. Passing a Host header via additional_headers
            # duplicates it and breaks DSH's Host/Origin fence + cookie audience.
            async with ws_connect(
                target,
                sock=upstream_sock,
                additional_headers=headers,
                subprotocols=subprotocols or None,
                open_timeout=10,
                max_size=None,
                proxy=None,
            ) as upstream:
                await websocket.accept(subprotocol=upstream.subprotocol)

                async def client_to_upstream() -> None:
                    try:
                        while True:
                            message = await websocket.receive()
                            if message["type"] == "websocket.disconnect":
                                return
                            if message.get("text") is not None:
                                await upstream.send(message["text"])
                            elif message.get("bytes") is not None:
                                await upstream.send(message["bytes"])
                    except (WebSocketDisconnect, RuntimeError):
                        return

                async def upstream_to_client() -> None:
                    try:
                        async for message in upstream:
                            if isinstance(message, bytes):
                                await websocket.send_bytes(message)
                            else:
                                await websocket.send_text(message)
                    except Exception:
                        return

                tasks = [
                    asyncio.create_task(client_to_upstream()),
                    asyncio.create_task(upstream_to_client()),
                ]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    task.result() if not task.cancelled() else None
        except Exception:
            try:
                upstream_sock.close()
            except OSError:
                pass
            try:
                await websocket.close(code=1011)
            except Exception:
                pass


def create_gateway_app(
    supervisor: DshSupervisor | None = None, workspace_id: str | None = None
) -> Starlette:
    gateway = WorkspaceGateway(supervisor, workspace_id)
    routes = [
        Route("/aop-launch", gateway.aop_launch, methods=["GET"]),
        Route(
            "/{path:path}",
            gateway.proxy_http,
            methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        ),
        WebSocketRoute("/{path:path}", gateway.proxy_websocket),
    ]
    return Starlette(
        routes=routes,
        middleware=[Middleware(RequestContextMiddleware, service="gateway")],
        debug=False,
    )


app = create_gateway_app()
