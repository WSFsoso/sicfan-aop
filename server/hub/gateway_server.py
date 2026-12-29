from __future__ import annotations

import threading
from typing import Any

from hub.config import get_settings

_server = None
_thread: threading.Thread | None = None
# Port-direct workspaces: one dedicated gateway listener per user port.
_port_servers: dict[int, tuple[Any, threading.Thread]] = {}
_port_lock = threading.Lock()


def _build_server(app: Any, host: str, port: int) -> Any:
    import uvicorn

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    return server


def _run_server(server: Any) -> None:
    try:
        server.run()
    except BaseException:
        pass


def start_gateway_server() -> None:
    global _server, _thread
    settings = get_settings()
    if not settings.dsh_gateway_enabled:
        return
    if _thread is not None and _thread.is_alive():
        return

    from hub.observability import configure_logging
    from hub.workspace_gateway import create_gateway_app

    configure_logging()
    server = _build_server(
        create_gateway_app(),
        settings.dsh_gateway_host,
        int(settings.dsh_gateway_port),
    )
    _server = server
    _thread = threading.Thread(
        target=_run_server, args=(server,), name="aop-dsh-gateway", daemon=True
    )
    _thread.start()


def ensure_workspace_gateway(port: int | None, workspace_id: str | None) -> None:
    """Start the dedicated gateway listener for one port-direct workspace.

    The listener is bound to a single workspace id; requests still have to
    carry the workspace host (``<host>:<port>``), so the Host/Origin fence and
    ticket host binding stay intact.
    """
    if not port or not workspace_id:
        return
    settings = get_settings()
    if not settings.dsh_gateway_enabled:
        return
    port = int(port)
    with _port_lock:
        existing = _port_servers.get(port)
        if existing is not None and existing[1].is_alive():
            return
        from hub.workspace_gateway import create_gateway_app

        try:
            server = _build_server(
                create_gateway_app(workspace_id=workspace_id),
                settings.dsh_gateway_host,
                port,
            )
        except Exception:
            return
        thread = threading.Thread(
            target=_run_server, args=(server,), name=f"aop-dsh-gw-{port}", daemon=True
        )
        _port_servers[port] = (server, thread)
        thread.start()


def start_workspace_gateways() -> None:
    """Start listeners for every workspace already assigned a gateway port."""
    settings = get_settings()
    if not settings.dsh_gateway_enabled:
        return
    try:
        from sqlalchemy import select

        from hub.database import SessionLocal
        from hub.models import WorkspaceInstance

        with SessionLocal() as db:
            rows = [
                (row[0], row[1])
                for row in db.execute(
                    select(WorkspaceInstance.id, WorkspaceInstance.gateway_port).where(
                        WorkspaceInstance.gateway_port.is_not(None)
                    )
                ).all()
            ]
    except Exception:
        return
    for workspace_id, port in rows:
        ensure_workspace_gateway(port, workspace_id)


def _stop_port_gateways() -> None:
    with _port_lock:
        servers = list(_port_servers.values())
        _port_servers.clear()
    for server, _thread in servers:
        server.should_exit = True
    for _server_obj, thread in servers:
        thread.join(timeout=10)


def stop_gateway_server() -> None:
    global _server, _thread
    if _server is not None:
        _server.should_exit = True
    if _thread is not None:
        _thread.join(timeout=10)
    _server = None
    _thread = None
    _stop_port_gateways()
