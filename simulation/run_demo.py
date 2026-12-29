from __future__ import annotations

import argparse
import ipaddress
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SERVER_DIR = ROOT.parent / "server"
DATA_DIR = ROOT / "data"
WORKSPACE_DIR = DATA_DIR / "workspaces"
MOCK_STATE_DIR = DATA_DIR / "mock-state"
DSH_HOME_DIR = DATA_DIR / "dsh-home"
DSH_LOG_DIR = DATA_DIR / "logs"
DEMO_DB = DATA_DIR / "demo.db"
HUB_PORT = 8765
GATEWAY_PORT = 3181
# Port-direct workspaces (used when --lan is a bare IP): each user gets
# http://<ip>:<port>/ with its own gateway listener, so a virtual network
# (Tailscale/WireGuard) needs no wildcard DNS or hosts entries.
WORKSPACE_PORT_BASE = 4100
DEMO_PASSWORD = "demo-password-123"
HUB_URL = f"http://localhost:{HUB_PORT}"
HUB_PROBE_URL = f"http://127.0.0.1:{HUB_PORT}"
ENV_FILE = ROOT / ".env"


def load_local_env() -> None:
    if not ENV_FILE.is_file():
        return
    for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Start the local SicFAN demo")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the hub in a browser")
    parser.add_argument("--reset", action="store_true", help="Recreate the local demo database")
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Use the lightweight mock workspace instead of real DSH Web",
    )
    parser.add_argument(
        "--lan",
        metavar="DOMAIN",
        default=None,
        help=(
            "Bind hub and workspace gateway on 0.0.0.0 for LAN testing. A "
            "domain (e.g. --lan aop.lan) uses <user>.<DOMAIN> workspaces and "
            "needs wildcard DNS; a bare IP (e.g. --lan 100.64.0.5) switches to "
            "port-direct workspaces http://<ip>:4100/ with no DNS at all."
        ),
    )
    return parser.parse_args()


def is_ip_literal(value: str | None) -> bool:
    if not value:
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def detect_lan_ip() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("10.255.255.255", 1))
            return sock.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def ensure_dependencies() -> None:
    try:
        import alembic  # noqa: F401
        import fastapi  # noqa: F401
        import sqlalchemy  # noqa: F401
        import uvicorn  # noqa: F401
    except ImportError as exc:
        raise SystemExit(
            "Server dependencies are missing. Run with the server virtualenv, for example:\n"
            "  server/.venv/Scripts/python.exe simulation/run_demo.py\n"
            "  server/.venv/bin/python simulation/run_demo.py"
        ) from exc


def configure_environment(reset: bool, *, mock: bool = False, lan: str | None = None) -> dict[str, str]:
    load_local_env()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if reset:
        for suffix in ("", "-wal", "-shm"):
            path = Path(str(DEMO_DB) + suffix)
            if path.exists():
                path.unlink()
    env = os.environ.copy()
    # SMTP settings are opt-in: when present in simulation/.env (or the shell)
    # invite/password-reset/lifecycle emails are delivered; otherwise they are skipped.
    public_base = f"http://{lan}:{HUB_PORT}" if lan else HUB_URL
    workspace_base = f"http://{lan}:{GATEWAY_PORT}" if lan else f"http://localhost:{GATEWAY_PORT}"
    gateway_host = "0.0.0.0" if lan else "127.0.0.1"
    port_mode = is_ip_literal(lan)
    env.update(
        {
            "HUB_DATABASE_URL": f"sqlite:///{DEMO_DB.as_posix()}",
            "HUB_JWT_SECRET": "local-simulation-secret-with-at-least-32-characters",
            "HUB_BOOTSTRAP_TOKEN": "local-bootstrap-token-with-at-least-32-characters",
            "HUB_CREDENTIAL_ENCRYPTION_KEY": "local-simulation-model-key-encryption-secret",
            "HUB_PUBLIC_BASE_URL": public_base,
            "HUB_ACCESS_TOKEN_MINUTES": "60",
            "HUB_ALLOWED_ORIGINS": "",
            "HUB_DSH_HOME_ROOT": str(DSH_HOME_DIR),
            "HUB_WORKSPACE_ROOT": str(WORKSPACE_DIR),
            "HUB_DSH_LOG_DIR": str(DSH_LOG_DIR),
            "HUB_DSH_SUPERVISOR_ENABLED": "true",
            "HUB_DSH_SUPERVISOR_SECONDS": "5",
            "HUB_DSH_GATEWAY_ENABLED": "true",
            "HUB_DSH_GATEWAY_HOST": gateway_host,
            "HUB_DSH_GATEWAY_PORT": str(GATEWAY_PORT),
            "HUB_WORKSPACE_PUBLIC_BASE_URL": workspace_base,
            "HUB_WORKSPACE_PORT_BASE": str(WORKSPACE_PORT_BASE) if port_mode else "0",
        }
    )
    if mock:
        env["HUB_DSH_NODE_BIN"] = sys.executable
        env["HUB_DSH_ENTRY_BIN"] = str(ROOT / "mock_dsh_web.py")
    else:
        env["HUB_DSH_NODE_BIN"] = ""
        env["HUB_DSH_ENTRY_BIN"] = ""
    os.environ.update(env)
    return env


def ensure_port_free(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.25)
        if sock.connect_ex(("127.0.0.1", port)) == 0:
            raise SystemExit(f"Port {port} is already in use; stop the existing process and retry")


def migrate(env: dict[str, str]) -> None:
    import subprocess

    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(SERVER_DIR / "alembic.ini"), "upgrade", "head"],
        cwd=SERVER_DIR,
        env=env,
        check=True,
    )


def seed_demo_data() -> None:
    sys.path.insert(0, str(SERVER_DIR))
    from sqlalchemy import select

    from hub.database import SessionLocal
    from hub.models import Device, Task, User, utcnow
    from hub.security import hash_password, hash_token

    with SessionLocal() as db:
        def ensure_user(
            username: str,
            display_name: str,
            role: str,
            email: str,
        ) -> User:
            user = db.scalar(select(User).where(User.username == username))
            if user is None:
                user = User(
                    username=username,
                    display_name=display_name,
                    email=email,
                    email_verified_at=utcnow(),
                    password_hash=hash_password(DEMO_PASSWORD),
                    role=role,
                )
                db.add(user)
                db.flush()
            else:
                user.display_name = display_name
                # Preserve an email bound from the console across restarts; --reset
                # recreates the demo DB and restores the defaults.
                if not user.email:
                    user.email = email
                    user.email_verified_at = utcnow()
                user.password_hash = hash_password(DEMO_PASSWORD)
                user.role = role
                user.is_active = True
                user.token_version += 1
            return user

        admin = ensure_user("admin", "管理员", "admin", "admin@example.com")
        ensure_user("alice", "Alice", "member", "alice@example.com")
        ensure_user("bob", "Bob", "member", "bob@example.com")
        db.flush()

        device = db.scalar(select(Device).where(Device.name == "演示共享节点"))
        if device is None:
            device = Device(
                owner_id=admin.id,
                name="演示共享节点",
                platform="demo",
                capabilities=["dsh.run"],
                shared=True,
                key_hash=hash_token("demo-shared-device-key"),
            )
            db.add(device)
            db.flush()

        task = db.scalar(select(Task).where(Task.kind == "dsh.run", Task.device_id == device.id))
        if task is None:
            db.add(
                Task(
                    owner_id=admin.id,
                    device_id=device.id,
                    kind="dsh.run",
                    payload={"prompt": "演示任务：检查工作区"},
                    status="succeeded",
                    result={"worker": "demo", "note": "仅用于展示任务列表"},
                    completed_at=utcnow(),
                )
            )
        db.commit()


def seed_workspace_files() -> None:
    files = {
        "alice": {
            "README.md": "# Alice 的工作区\n\n这个目录同时供本地 DSH Web 和 mock 工作区使用。\n",
            "notes/today.md": "# 今日笔记\n\n- 验证 SicFAN 控制台入口\n- 测试工作区文件编辑\n",
            "output/report.csv": "item,value\nalpha,12\nbeta,27\n",
        },
        "bob": {
            "README.md": "# Bob 的工作区\n\n与 Alice 使用独立目录和独立 DSH_HOME。\n",
            "drafts/plan.md": "# 计划\n\n1. 检查任务队列\n2. 编写示例文档\n",
        },
    }
    for slug, contents in files.items():
        root = WORKSPACE_DIR / slug
        root.mkdir(parents=True, exist_ok=True)
        for relative, content in contents.items():
            target = root / relative
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
    MOCK_STATE_DIR.mkdir(parents=True, exist_ok=True)
    DSH_HOME_DIR.mkdir(parents=True, exist_ok=True)
    DSH_LOG_DIR.mkdir(parents=True, exist_ok=True)


def seed_workspace_instances(lan: str | None = None) -> None:
    """Bind sanitized public DSH entries; supervisor starts instances on demand."""
    sys.path.insert(0, str(SERVER_DIR))
    from sqlalchemy import select

    from hub.config import get_settings
    from hub.database import SessionLocal
    from hub.models import User, WorkspaceInstance, new_id
    from hub.workspace_store import (
        allocate_workspace_port,
        normalize_dsh_url,
        port_mode_enabled,
        workspace_port_url,
    )

    settings = get_settings()
    domain = lan or "localhost"
    with SessionLocal() as db:
        if port_mode_enabled(settings):
            # Port-direct mode: re-address every instance (seeded users and
            # admin-bound workspaces) to http://<host>:<port>/ so bare-IP and
            # virtual-network (Tailscale/WireGuard) access needs no DNS.
            instances = list(
                db.scalars(
                    select(WorkspaceInstance).order_by(
                        WorkspaceInstance.created_at, WorkspaceInstance.id
                    )
                )
            )
            for instance in instances:
                port = allocate_workspace_port(
                    db, settings, exclude_workspace_id=instance.id
                )
                url = workspace_port_url(settings, port) if port is not None else None
                if port is None or url is None:
                    continue
                public_url, host, _ = normalize_dsh_url(url)
                if instance.public_url != public_url or instance.host != host:
                    instance.token_encrypted = None
                    instance.token_version = int(instance.token_version or 0) + 1
                instance.public_url = public_url
                instance.host = host
                instance.gateway_port = port
                instance.internal_port = None
                instance.pid = None
                instance.status = "stopped"
                instance.desired_state = "stopped"
                instance.last_error = None
                user = db.get(User, instance.user_id)
                if user is not None:
                    user.dsh_web_url = public_url
            db.commit()
            return
        for username in ("alice", "bob"):
            user = db.scalar(select(User).where(User.username == username))
            if user is None:
                continue
            public_url = f"http://{username}.{domain}:{GATEWAY_PORT}/"
            host = f"{username}.{domain}:{GATEWAY_PORT}"
            user.dsh_web_url = public_url
            instance = db.scalar(
                select(WorkspaceInstance).where(WorkspaceInstance.user_id == user.id)
            )
            if instance is None:
                db.add(
                    WorkspaceInstance(
                        id=new_id(),
                        user_id=user.id,
                        slug=username,
                        public_url=public_url,
                        host=host,
                        status="stopped",
                        desired_state="stopped",
                    )
                )
            else:
                instance.slug = username
                instance.public_url = public_url
                instance.host = host
                instance.status = "stopped"
                instance.desired_state = "stopped"
                instance.pid = None
                instance.token_encrypted = None
                instance.last_error = None
        db.commit()


def wait_for_hub(thread: threading.Thread) -> None:
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        if not thread.is_alive():
            raise SystemExit("Hub exited during startup; review the log above")
        try:
            with urllib.request.urlopen(f"{HUB_PROBE_URL}/readyz", timeout=1) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.3)
    raise SystemExit("Hub did not become ready within 25 seconds")


def wait_for_port(port: int) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.3)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    raise SystemExit(f"Workspace gateway did not start on port {port}")


def start_hub(host: str = "127.0.0.1"):
    sys.path.insert(0, str(SERVER_DIR))
    import uvicorn

    import hub.main as hub_module

    config = uvicorn.Config(
        hub_module.app,
        host=host,
        port=HUB_PORT,
        log_level="info",
    )
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    thread = threading.Thread(target=server.run, name="aop-hub", daemon=True)
    thread.start()
    return server, thread, hub_module


def stop_hub(server, thread: threading.Thread | None) -> None:
    if server is not None:
        server.should_exit = True
    if thread is not None:
        thread.join(timeout=15)
    try:
        from hub.supervisor import reset_supervisor

        reset_supervisor()
    except Exception:
        pass


def workspace_entries() -> list[tuple[str, str | None, int | None]]:
    """Return (username, public_url, gateway_port) for every bound workspace."""
    sys.path.insert(0, str(SERVER_DIR))
    from sqlalchemy import select

    from hub.database import SessionLocal
    from hub.models import User, WorkspaceInstance

    with SessionLocal() as db:
        rows = db.execute(
            select(
                User.username,
                WorkspaceInstance.public_url,
                WorkspaceInstance.gateway_port,
            )
            .join(WorkspaceInstance, WorkspaceInstance.user_id == User.id)
            .order_by(User.username)
        ).all()
    return [(name, url, port) for name, url, port in rows]


def main() -> None:
    args = parse_args()
    ensure_dependencies()
    ensure_port_free(HUB_PORT)
    ensure_port_free(GATEWAY_PORT)
    env = configure_environment(args.reset, mock=args.mock, lan=args.lan)
    migrate(env)
    seed_demo_data()
    seed_workspace_files()
    seed_workspace_instances(args.lan)
    hub_url = f"http://{args.lan}:{HUB_PORT}" if args.lan else HUB_URL
    domain = args.lan or "localhost"
    entries = workspace_entries()
    port_mode = is_ip_literal(args.lan)

    server = None
    hub_thread = None
    try:
        server, hub_thread, _hub_module = start_hub("0.0.0.0" if args.lan else "127.0.0.1")
        wait_for_hub(hub_thread)
        wait_for_port(GATEWAY_PORT)
        if port_mode:
            for _name, _url, port in entries:
                if port:
                    wait_for_port(port)
        mode = "轻量 mock 工作区" if args.mock else "真实 DSH Web"
        print(f"\nSicFAN · 本地演示已启动（{mode}）", flush=True)
        print(f"  中枢控制台: {hub_url}/web/", flush=True)
        if args.lan:
            lan_ip = detect_lan_ip()
            if port_mode:
                ports = sorted({port for _n, _u, port in entries if port})
                span = f"{ports[0]}–{ports[-1]}" if ports else str(WORKSPACE_PORT_BASE)
                print(
                    f"  局域网/Tailscale IP: {lan_ip}（hub 与各工作区端口已监听 0.0.0.0；"
                    f"需放行 TCP {HUB_PORT} 与 {span}）",
                    flush=True,
                )
                print("  端口直连模式：不需要 hosts 或通配域名，直接用 IP 访问即可。", flush=True)
            else:
                print(f"  局域网 IP:  {lan_ip}（hub 与网关已监听 0.0.0.0；需在防火墙放行 TCP {HUB_PORT},{GATEWAY_PORT}）", flush=True)
                print(
                    f"  测试机 hosts: {lan_ip} {args.lan} alice.{args.lan} bob.{args.lan}",
                    flush=True,
                )
        print("  管理员:     admin / demo-password-123", flush=True)
        print("  用户 Alice: alice / demo-password-123", flush=True)
        print("  用户 Bob:   bob / demo-password-123", flush=True)
        for username in ("alice", "bob"):
            url = next((u for n, u, _p in entries if n == username and u), None)
            if url is None:
                url = f"http://{username}.{domain}:{GATEWAY_PORT}/"
            print(f"  {username} 工作区入口: {url}", flush=True)
        print("  工作区入口不再包含 DSH 启动令牌；点击“打开 DSH 工作区”会生成一次性票据。", flush=True)
        print("  首次打开时 supervisor 会按需启动该用户的 DSH 实例，后续由健康检查与崩溃重启托管。", flush=True)
        if args.mock:
            print("  当前为 mock 工作区，不运行真实 DSH。", flush=True)
        print("  按 Ctrl+C 停止全部进程。\n", flush=True)
        if not args.no_browser and not args.lan:
            webbrowser.open(f"{HUB_URL}/web/")
        while hub_thread.is_alive():
            hub_thread.join(0.5)
    except KeyboardInterrupt:
        print("\n正在停止本地演示…", flush=True)
    finally:
        stop_hub(server, hub_thread)


if __name__ == "__main__":
    main()
