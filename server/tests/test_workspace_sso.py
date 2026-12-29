from __future__ import annotations

import base64
import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import uvicorn
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect
from websockets.sync.server import serve as ws_serve

from hub import model_defaults
from hub.config import get_settings
from hub.database import SessionLocal
from hub.models import (
    LifecycleAudit,
    Project,
    Role,
    RoleProjectBinding,
    RoleSession,
    User,
    WorkspaceInstance,
    WorkspaceTicket,
    utcnow,
)
from hub.security import hash_token
from hub.supervisor import DshSupervisor, DshSupervisorError, current_config_version
from hub.workspace_gateway import create_gateway_app
from hub.workspace_secrets import decrypt_secret
from hub.workspace_tickets import consume_ticket

FAKE_DSH = r'''
import json, os, secrets, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

args = sys.argv[1:]
def arg(name):
    return args[args.index(name) + 1] if name in args else ""

port = int(arg("--port"))
public_url = arg("--public-url")
cwd = Path.cwd()
(cwd / ".fake_dsh_env.json").write_text(json.dumps(dict(os.environ)), encoding="utf-8")
if (cwd / "fake_fail").exists():
    print("simulated startup failure", flush=True)
    sys.exit(3)
fail_key_path = cwd / "fake_fail_key"
if fail_key_path.exists():
    blocked = fail_key_path.read_text(encoding="utf-8").strip()
    if blocked and os.environ.get("DEEPSEEK_API_KEY", "") == blocked:
        print("simulated startup failure for model key", flush=True)
        sys.exit(3)

token = "tok-" + secrets.token_hex(8)
print(f"dsh web: {public_url.rstrip('/')}/?token={token}", flush=True)

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *args):
        pass
    def _send(self, status, body=b"", headers=None):
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)
    def do_GET(self):
        parsed = urlsplit(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path == "/" and qs.get("token") == [token]:
            self._send(303, b"", {
                "Location": "/",
                "Set-Cookie": f"fake_dsh_session={token}; Path=/; HttpOnly; SameSite=Strict",
            })
            return
        cookies = self.headers.get("Cookie", "")
        if parsed.path != "/health" and f"fake_dsh_session={token}" not in cookies:
            self._send(401, b"unauthorized")
            return
        if parsed.path == "/health":
            self._send(200, b"ok")
            return
        if parsed.path == "/plugins/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b"data: first\n\n")
            self.wfile.flush()
            time.sleep(1.5)
            self.wfile.write(b"data: second\n\n")
            self.wfile.flush()
            self.close_connection = True
            return
        if parsed.path == "/set-cookie":
            self._send(200, b"ok", {"Set-Cookie": "extra_cookie=1; Path=/; HttpOnly"})
            return
        if parsed.path == "/echo-headers":
            self._send(200, json.dumps({k.lower(): v for k, v in self.headers.items()}).encode())
            return
        self._send(200, ("hello:" + parsed.path + "?" + parsed.query).encode())

ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
'''


def _free_port_start() -> int:
    for base in range(35000, 60000, 20):
        sockets = []
        try:
            for port in range(base, base + 20):
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.bind(("127.0.0.1", port))
                sockets.append(sock)
            return base
        except OSError:
            continue
        finally:
            for sock in sockets:
                sock.close()
    raise RuntimeError("No free port block available")


@pytest.fixture
def fake_dsh(tmp_path):
    script = tmp_path / "fake_dsh.py"
    script.write_text(FAKE_DSH, encoding="utf-8")
    runtime_root = tmp_path / "runtime"
    port_start = _free_port_start()

    def factory(**overrides):
        values = dict(
            dsh_node_bin=sys.executable,
            dsh_entry_bin=str(script),
            dsh_home_root=str(runtime_root / "dsh-homes"),
            workspace_root=str(runtime_root / "workspaces"),
            dsh_log_dir=str(runtime_root / "logs"),
            dsh_port_start=port_start,
            dsh_port_count=20,
            dsh_start_timeout_seconds=20,
            dsh_health_timeout_seconds=0.5,
            dsh_health_failures=2,
            dsh_max_restart_attempts=3,
            dsh_restart_backoff_seconds=0.0,
            dsh_log_max_bytes=262144,
            dsh_log_backups=2,
            dsh_idle_seconds=0,
            dsh_rollout_enabled=True,
            dsh_supervisor_enabled=False,
        )
        values.update(overrides)
        return get_settings().model_copy(update=values)

    return factory


@pytest.fixture
def make_supervisor(fake_dsh):
    created: list[DshSupervisor] = []

    def factory(**overrides):
        supervisor = DshSupervisor(fake_dsh(**overrides))
        created.append(supervisor)
        return supervisor

    yield factory
    for supervisor in created:
        supervisor.shutdown()


def _bind(client, admin_headers, user_id: str, url: str):
    response = client.patch(
        f"/api/v1/admin/users/{user_id}/dsh-web",
        headers=admin_headers,
        json={"url": url},
    )
    assert response.status_code == 200, response.text
    return response


def _create_members(client, make_user, login, auth_headers):
    admin = make_user()
    member = make_user(username="member", role="member")
    admin_tokens = login()
    member_tokens = login(username="member")
    return (
        admin,
        member,
        auth_headers(admin_tokens),
        auth_headers(member_tokens),
    )


def test_workspace_binding_moves_startup_token_to_secret_store(
    client, make_user, login, auth_headers
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    legacy = "https://member.dsh.example.com/ui/?token=startup-secret-token"
    _bind(client, admin_headers, member.id, legacy)

    with SessionLocal() as db:
        user = db.get(User, member.id)
        assert user.dsh_web_url == "https://member.dsh.example.com/"
        instance = db.scalar(
            select(WorkspaceInstance).where(WorkspaceInstance.user_id == member.id)
        )
        assert instance is not None
        assert instance.public_url == "https://member.dsh.example.com/"
        assert instance.host == "member.dsh.example.com"
        assert instance.token_encrypted
        assert "startup-secret-token" not in instance.token_encrypted
        assert decrypt_secret(get_settings(), instance.token_encrypted) == "startup-secret-token"
        assert instance.token_version == 1

    workspace = client.get("/api/v1/workspace", headers=member_headers).json()
    assert workspace == {
        "user_id": member.id,
        "dsh_web_url": "https://member.dsh.example.com/",
        "dsh_web_configured": True,
    }
    assert "startup-secret-token" not in json.dumps(workspace)

    launch = client.post("/api/v1/workspace/launch", headers=member_headers)
    assert launch.status_code == 200, launch.text
    assert launch.headers["cache-control"] == "no-store"
    body = launch.json()
    ticket = body["ticket"]
    assert ticket.startswith("dsh_launch_")
    assert body["launch_url"] == (
        "https://member.dsh.example.com/aop-launch?ticket=" + ticket
    )
    expires = body["expires_at"]
    assert expires
    parsed = urlsplit(body["launch_url"])
    assert parsed.netloc == "member.dsh.example.com"
    assert parsed.path == "/aop-launch"
    assert parse_qs(parsed.query)["ticket"] == [ticket]

    with SessionLocal() as db:
        rows = list(db.scalars(select(WorkspaceTicket)))
        assert len(rows) == 1
        assert rows[0].ticket_hash == hash_token(ticket)
        assert rows[0].ticket_hash != ticket
        assert rows[0].host == "member.dsh.example.com"
        assert rows[0].consumed_at is None
        assert ticket not in json.dumps(
            {
                "id": rows[0].id,
                "ticket_hash": rows[0].ticket_hash,
                "host": rows[0].host,
            }
        )
        audits = list(db.scalars(select(LifecycleAudit)))
        issued = [a for a in audits if a.action == "workspace.ticket.issued"]
        assert len(issued) == 1
        assert ticket not in json.dumps(issued[0].metadata_json)
        assert "startup-secret-token" not in json.dumps(issued[0].metadata_json)

    # A second launch revokes the first outstanding ticket.
    second = client.post("/api/v1/workspace/launch", headers=member_headers)
    assert second.status_code == 200
    with SessionLocal() as db:
        first_row = db.scalar(
            select(WorkspaceTicket).where(WorkspaceTicket.ticket_hash == hash_token(ticket))
        )
        assert first_row.revoked_at is not None
        assert consume_ticket(
            get_settings(), db, ticket, "member.dsh.example.com"
        ).reason == "revoked"

    # Unconfigured users cannot launch.
    other = make_user(username="other", role="member")
    other_tokens = login(username="other")
    missing = client.post(
        "/api/v1/workspace/launch", headers=auth_headers(other_tokens)
    )
    assert missing.status_code == 409


def test_ticket_consumption_is_one_time_expiring_and_host_bound(
    client, make_user, login, auth_headers
):
    reference = utcnow()
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    _bind(client, admin_headers, member.id, "https://member.dsh.example.com/")
    body = client.post("/api/v1/workspace/launch", headers=member_headers).json()
    ticket = body["ticket"]
    expires_at = __import__("datetime").datetime.fromisoformat(body["expires_at"])
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=reference.tzinfo)
    delta = (expires_at - reference).total_seconds()
    assert 25 <= delta <= 61

    settings = get_settings()
    with SessionLocal() as db:
        result = consume_ticket(settings, db, ticket, "member.dsh.example.com")
        assert result.ok is True
        assert result.user_id == member.id
        assert result.workspace_id is not None
    with SessionLocal() as db:
        replay = consume_ticket(settings, db, ticket, "member.dsh.example.com")
        assert replay.ok is False
        assert replay.reason == "consumed"

    # Wrong host does not consume the ticket; the correct host still can.
    second = client.post("/api/v1/workspace/launch", headers=member_headers).json()["ticket"]
    with SessionLocal() as db:
        wrong = consume_ticket(settings, db, second, "evil.dsh.example.com")
        assert wrong.ok is False
        assert wrong.reason == "host_mismatch"
    with SessionLocal() as db:
        right = consume_ticket(settings, db, second, "member.dsh.example.com")
        assert right.ok is True

    # Expired tickets are rejected.
    third = client.post("/api/v1/workspace/launch", headers=member_headers).json()["ticket"]
    with SessionLocal() as db:
        row = db.scalar(
            select(WorkspaceTicket).where(WorkspaceTicket.ticket_hash == hash_token(third))
        )
        row.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    with SessionLocal() as db:
        expired = consume_ticket(settings, db, third, "member.dsh.example.com")
        assert expired.ok is False
        assert expired.reason == "expired"
        rejected = list(
            db.scalars(
                select(LifecycleAudit).where(
                    LifecycleAudit.action == "workspace.launch.rejected"
                )
            )
        )
        reasons = {entry.metadata_json.get("reason") for entry in rejected}
        assert {"consumed", "host_mismatch", "expired"}.issubset(reasons)
        for entry in rejected:
            serialized = json.dumps(entry.metadata_json)
            assert ticket not in serialized
            assert third not in serialized
            assert second not in serialized


def test_launch_gateway_on_demand_start_cookie_and_proxy(
    client, make_user, login, auth_headers, make_supervisor
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    _bind(client, admin_headers, member.id, "http://localhost:3181/")
    model = client.put(
        "/api/v1/admin/model-default",
        headers=admin_headers,
        json={
            "api_key": "sk-default-test-key-1234567890",
            "base_url": "https://api.deepseek.com",
            "clear_key": False,
        },
    )
    assert model.status_code == 200, model.text

    supervisor = make_supervisor()
    launch = client.post("/api/v1/workspace/launch", headers=member_headers).json()
    ticket = launch["ticket"]
    assert launch["launch_url"] == f"http://localhost:3181/aop-launch?ticket={ticket}"

    before = supervisor.snapshot(member.id)
    assert before["status"] == "stopped"
    assert before["healthy"] is False

    gateway_app = create_gateway_app(supervisor)
    with TestClient(gateway_app, base_url="http://localhost:3181") as gateway:
        # Unauthenticated access to the proxied app is not silently allowed.
        unauth = gateway.get("/")
        assert unauth.status_code == 401

        launched = gateway.get(
            f"/aop-launch?ticket={ticket}", follow_redirects=False
        )
        assert launched.status_code == 303, launched.text
        assert launched.headers["location"] == "/"
        assert launched.headers["cache-control"] == "no-store"
        cookies = launched.headers.get_list("set-cookie")
        assert len(cookies) >= 1
        assert "fake_dsh_session=" in cookies[0]
        assert "HttpOnly" in cookies[0]
        assert "token=" not in launched.headers["location"]
        assert launched.content == b""

        after = supervisor.snapshot(member.id)
        assert after["status"] == "running"
        assert after["healthy"] is True
        assert after["token_version"] == 1
        assert after["running_version"] == 1
        assert after["role_sessions_restored"] == 0

        with SessionLocal() as db:
            instance = db.scalar(
                select(WorkspaceInstance).where(WorkspaceInstance.user_id == member.id)
            )
            token = decrypt_secret(supervisor.settings, instance.token_encrypted)
            assert token.startswith("tok-")
            assert token not in instance.token_encrypted
        assert f"fake_dsh_session={token}" in cookies[0]

        # Replay is rejected and does not restart or re-exchange anything.
        replay = gateway.get(
            f"/aop-launch?ticket={ticket}", follow_redirects=False
        )
        assert replay.status_code == 401
        assert supervisor.snapshot(member.id)["token_version"] == 1

        # The issued cookie unlocks the proxied DSH UI.
        page = gateway.get("/", headers={"Cookie": f"fake_dsh_session={token}"})
        assert page.status_code == 200
        assert page.text == "hello:/?"
        health = gateway.get("/health", headers={"Cookie": f"fake_dsh_session={token}"})
        assert health.status_code == 200
        assert health.text == "ok"
        gateway.cookies.clear()
        no_cookie = gateway.get("/?x=1")
        assert no_cookie.status_code == 401

        # Long-term startup tokens are not accepted from browsers.
        direct = gateway.get("/?token=" + token)
        assert direct.status_code == 400
        assert token not in direct.text
        unknown = TestClient(gateway_app).get("/")
        assert unknown.status_code == 404

    # DSH child environment is scrubbed and isolated per user.
    workspace_root = Path(supervisor.settings.workspace_root)
    home_root = Path(supervisor.settings.dsh_home_root)
    env_snapshot = json.loads(
        (workspace_root / "member" / ".fake_dsh_env.json").read_text(encoding="utf-8")
    )
    assert env_snapshot["DSH_HOME"] == str((home_root / "member").resolve())
    assert env_snapshot["HOME"] == str((home_root / "member").resolve())
    assert env_snapshot["XDG_CACHE_HOME"].startswith(str((home_root / "member").resolve()))
    assert env_snapshot["DO_NOT_TRACK"] == "1"
    assert env_snapshot["NO_COLOR"] == "1"
    assert env_snapshot["DEEPSEEK_API_KEY"] == "sk-default-test-key-1234567890"
    assert env_snapshot["DEEPSEEK_BASE_URL"] == "https://api.deepseek.com"
    for forbidden in (
        "HUB_JWT_SECRET",
        "HUB_BOOTSTRAP_TOKEN",
        "HUB_CREDENTIAL_ENCRYPTION_KEY",
        "HUB_DATABASE_URL",
        "NODE_OPTIONS",
        "SSH_CONNECTION",
        "SSH_TTY",
    ):
        if forbidden in env_snapshot:
            # DEEPSEEK_* fallback may legitimately be injected; HUB secrets never are.
            raise AssertionError(f"DSH child inherited forbidden variable {forbidden}")
    assert all(not key.startswith("HUB_") for key in env_snapshot)
    assert not any(key.startswith("SSH_") for key in env_snapshot)

    # Startup log and audit trail never contain the DSH token or launch ticket.
    log_path = Path(supervisor.settings.dsh_log_dir) / "member" / "dsh.log"
    log_text = log_path.read_text(encoding="utf-8")
    assert "token=***" in log_text
    assert token not in log_text
    assert f"?token={token}" not in log_text
    with SessionLocal() as db:
        audits = list(db.scalars(select(LifecycleAudit)))
        actions = {entry.action for entry in audits}
        assert {
            "workspace.ticket.issued",
            "workspace.launch.consumed",
            "workspace.dsh.started",
            "workspace.launch.succeeded",
        }.issubset(actions)
        for entry in audits:
            serialized = json.dumps(entry.metadata_json)
            assert token not in serialized
            assert ticket not in serialized
            assert "fake_dsh_session" not in serialized


def test_gateway_streams_event_source_without_buffering(
    client, make_user, login, auth_headers, make_supervisor
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        gateway_port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{gateway_port}"
    _bind(client, admin_headers, member.id, f"{base}/")

    supervisor = make_supervisor()
    launch = client.post("/api/v1/workspace/launch", headers=member_headers).json()
    gateway_app = create_gateway_app(supervisor)
    server = uvicorn.Server(
        uvicorn.Config(
            gateway_app,
            host="127.0.0.1",
            port=gateway_port,
            log_level="warning",
            lifespan="off",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.time() + 10
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        assert server.started, "gateway server did not start"

        with httpx.Client(timeout=15.0, trust_env=False) as http:
            launched = http.get(launch["launch_url"], follow_redirects=False)
            assert launched.status_code == 303, launched.text
            started = time.perf_counter()
            events: list[tuple[str, float]] = []
            with http.stream(
                "GET",
                f"{base}/plugins/events",
                headers={"Accept": "text/event-stream"},
            ) as stream:
                assert stream.status_code == 200
                assert stream.headers["content-type"].startswith("text/event-stream")
                for line in stream.iter_lines():
                    if not line:
                        continue
                    events.append((line, time.perf_counter() - started))
                    if len(events) == 2:
                        break
            assert [text for text, _ in events] == ["data: first", "data: second"]
            first_at = events[0][1]
            second_at = events[1][1]
            # The upstream pauses 1.5s between events; a buffering proxy would
            # hold the first event until the stream closes.
            assert first_at < 1.0, f"SSE was buffered: first event after {first_at:.2f}s"
            assert second_at - first_at >= 1.0
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_supervisor_restart_rotates_tokens_and_stop_clears_secrets(
    client, make_user, login, auth_headers, make_supervisor
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    _bind(client, admin_headers, member.id, "http://localhost:3185/")
    supervisor = make_supervisor()
    first = supervisor.start_instance(member.id, manual=True)
    assert first["status"] == "running"
    assert first["healthy"] is True
    assert first["token_version"] == 1
    assert first["internal_port"] >= supervisor.settings.dsh_port_start
    assert first["pid"]

    with SessionLocal() as db:
        instance = db.scalar(
            select(WorkspaceInstance).where(WorkspaceInstance.user_id == member.id)
        )
        token_one = decrypt_secret(supervisor.settings, instance.token_encrypted)
        assert token_one not in instance.token_encrypted
        home = Path(supervisor.settings.dsh_home_root) / "member"
        workspace = Path(supervisor.settings.workspace_root) / "member"
        assert home.is_dir() and workspace.is_dir()
        assert (workspace / ".fake_dsh_env.json").is_file()

    second = supervisor.restart_instance(member.id, manual=True)
    assert second["status"] == "running"
    assert second["token_version"] == 2
    with SessionLocal() as db:
        instance = db.scalar(
            select(WorkspaceInstance).where(WorkspaceInstance.user_id == member.id)
        )
        token_two = decrypt_secret(supervisor.settings, instance.token_encrypted)
        assert token_two != token_one

    stopped = supervisor.stop_instance(member.id)
    assert stopped["status"] == "stopped"
    assert stopped["healthy"] is False
    with SessionLocal() as db:
        instance = db.scalar(
            select(WorkspaceInstance).where(WorkspaceInstance.user_id == member.id)
        )
        assert instance.token_encrypted is None
        assert instance.pid is None
        audit = db.scalar(
            select(LifecycleAudit).where(LifecycleAudit.action == "workspace.dsh.stopped")
        )
        assert audit is not None


def test_supervisor_auto_restarts_crash_and_survives_restart_limit(
    client, make_user, login, auth_headers, make_supervisor
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    _bind(client, admin_headers, member.id, "http://localhost:3186/")
    supervisor = make_supervisor()
    supervisor.start_instance(member.id, manual=True)
    with SessionLocal() as db:
        instance = db.scalar(
            select(WorkspaceInstance).where(WorkspaceInstance.user_id == member.id)
        )
        token_one = decrypt_secret(supervisor.settings, instance.token_encrypted)
    runtime = supervisor._runtimes[member.id]
    runtime.process.kill()
    runtime.process.wait(timeout=5)
    supervisor.tick()
    snapshot = supervisor.snapshot(member.id)
    assert snapshot["status"] == "running"
    assert snapshot["healthy"] is True
    assert snapshot["restart_count"] >= 1
    assert snapshot["token_version"] == 2
    with SessionLocal() as db:
        instance = db.scalar(
            select(WorkspaceInstance).where(WorkspaceInstance.user_id == member.id)
        )
        token_two = decrypt_secret(supervisor.settings, instance.token_encrypted)
        assert token_two != token_one
        actions = {row.action for row in db.scalars(select(LifecycleAudit))}
        assert "workspace.dsh.crashed" in actions

    # A workspace that keeps failing to start hits the bounded retry limit.
    bob = make_user(username="bob", role="member")
    _bind(client, admin_headers, bob.id, "http://localhost:3187/")
    bob_workspace = Path(supervisor.settings.workspace_root) / "bob"
    bob_workspace.mkdir(parents=True, exist_ok=True)
    (bob_workspace / "fake_fail").write_text("1", encoding="utf-8")
    with SessionLocal() as db:
        row = db.scalar(select(WorkspaceInstance).where(WorkspaceInstance.user_id == bob.id))
        row.desired_state = "running"
        db.commit()
    supervisor.tick()
    first_fail = supervisor.snapshot(bob.id)
    assert first_fail["status"] == "crashed"
    assert first_fail["healthy"] is False
    assert "simulated startup failure" in first_fail["last_error"]
    assert supervisor.snapshot(bob.id)["restart_count"] == 1
    # Repeated ticks respect max attempts and end in terminal error state.
    for _ in range(6):
        supervisor.tick()
    exhausted = supervisor.snapshot(bob.id)
    assert exhausted["status"] == "error"
    assert "restart limit reached" in exhausted["last_error"]
    attempts = exhausted["restart_count"]
    assert attempts == 3
    supervisor.tick()
    assert supervisor.snapshot(bob.id)["restart_count"] == attempts
    assert supervisor.snapshot(bob.id)["token_version"] == 0

    # Fixing the workspace and explicitly starting recovers it.
    (bob_workspace / "fake_fail").unlink()
    recovered = supervisor.start_instance(bob.id, manual=True)
    assert recovered["status"] == "running"
    assert recovered["healthy"] is True
    assert recovered["token_version"] == 1


def test_config_version_rollout_and_pause_on_failure(
    client, make_user, login, auth_headers, make_supervisor
):
    admin = make_user()
    alice = make_user(username="alice", role="member")
    bob = make_user(username="bob", role="member")
    admin_headers = auth_headers(login())
    _bind(client, admin_headers, alice.id, "http://localhost:3191/")
    _bind(client, admin_headers, bob.id, "http://localhost:3192/")
    initial = client.put(
        "/api/v1/admin/model-default",
        headers=admin_headers,
        json={
            "api_key": "sk-default-key-one-1234567890",
            "base_url": "https://api.deepseek.com",
            "clear_key": False,
        },
    )
    assert initial.status_code == 200, initial.text

    supervisor = make_supervisor()
    supervisor.start_instance(alice.id, manual=True)
    supervisor.start_instance(bob.id, manual=True)
    with SessionLocal() as db:
        assert current_config_version(db) == 1
    assert supervisor.snapshot(alice.id)["running_version"] == 1
    assert supervisor.snapshot(bob.id)["running_version"] == 1

    with SessionLocal() as db:
        model_defaults.update(
            db,
            supervisor.settings,
            api_key="sk-default-key-two-1234567890",
            base_url="https://api.deepseek.com",
            clear_key=False,
            updated_by=admin.id,
        )
    assert supervisor.snapshot(alice.id)["config_version"] == 2

    alice_workspace = Path(supervisor.settings.workspace_root) / "alice"
    (alice_workspace / "fake_fail").write_text("1", encoding="utf-8")
    supervisor.tick()

    alice_after = supervisor.snapshot(alice.id)
    bob_after = supervisor.snapshot(bob.id)
    assert alice_after["status"] == "error"
    assert alice_after["desired_state"] == "running"
    assert bob_after["status"] == "running"
    assert bob_after["healthy"] is True
    assert bob_after["running_version"] == 1
    assert bob_after["token_version"] == 1
    with SessionLocal() as db:
        paused = db.scalar(
            select(LifecycleAudit).where(
                LifecycleAudit.action == "workspace.dsh.rollout_paused"
            )
        )
        assert paused is not None
        assert paused.metadata_json["target_version"] == 2
        assert paused.metadata_json["rolled_back"] is False
        rollback = db.scalar(
            select(LifecycleAudit).where(
                LifecycleAudit.action == "workspace.dsh.rollout_rollback"
            )
        )
        assert rollback is not None
        assert rollback.metadata_json == {
            "target_version": 2,
            "restored_version": 1,
            "ok": False,
        }

    # Repeated ticks keep the rollout paused instead of hammering healthy nodes.
    supervisor.tick()
    assert supervisor.snapshot(bob.id)["running_version"] == 1

    (alice_workspace / "fake_fail").unlink()
    snapshots = {item["username"]: item for item in supervisor.resume_rollout()}
    assert snapshots["alice"]["status"] == "running"
    assert snapshots["alice"]["healthy"] is True
    assert snapshots["alice"]["running_version"] == 2
    assert snapshots["bob"]["status"] == "running"
    assert snapshots["bob"]["healthy"] is True
    assert snapshots["bob"]["running_version"] == 2
    assert snapshots["bob"]["token_version"] == 2
    for username in ("alice", "bob"):
        env_snapshot = json.loads(
            (
                Path(supervisor.settings.workspace_root)
                / username
                / ".fake_dsh_env.json"
            ).read_text(encoding="utf-8")
        )
        assert env_snapshot["DEEPSEEK_API_KEY"] == "sk-default-key-two-1234567890"


def test_config_version_rollout_rolls_back_to_applied_config(
    client, make_user, login, auth_headers, make_supervisor
):
    admin = make_user()
    alice = make_user(username="alice", role="member")
    bob = make_user(username="bob", role="member")
    admin_headers = auth_headers(login())
    _bind(client, admin_headers, alice.id, "http://localhost:3193/")
    _bind(client, admin_headers, bob.id, "http://localhost:3194/")
    initial = client.put(
        "/api/v1/admin/model-default",
        headers=admin_headers,
        json={
            "api_key": "sk-default-key-one-1234567890",
            "base_url": "https://api.deepseek.com",
            "clear_key": False,
        },
    )
    assert initial.status_code == 200, initial.text

    supervisor = make_supervisor()
    supervisor.start_instance(alice.id, manual=True)
    supervisor.start_instance(bob.id, manual=True)
    workspace_root = Path(supervisor.settings.workspace_root)
    alice_workspace = workspace_root / "alice"
    (alice_workspace / "fake_fail_key").write_text(
        "sk-default-key-two-1234567890", encoding="utf-8"
    )

    with SessionLocal() as db:
        model_defaults.update(
            db,
            supervisor.settings,
            api_key="sk-default-key-two-1234567890",
            base_url="https://api.deepseek.com",
            clear_key=False,
            updated_by=admin.id,
        )
    assert supervisor.snapshot(alice.id)["config_version"] == 2
    supervisor.tick()

    alice_after = supervisor.snapshot(alice.id)
    bob_after = supervisor.snapshot(bob.id)
    # Alice's restart fails on the new key, then rolls back to the applied key.
    assert alice_after["status"] == "running"
    assert alice_after["healthy"] is True
    assert alice_after["desired_state"] == "running"
    assert alice_after["running_version"] == 1
    assert alice_after["token_version"] == 2
    # Bob was not touched because the rollout stopped at Alice's failure.
    assert bob_after["status"] == "running"
    assert bob_after["healthy"] is True
    assert bob_after["running_version"] == 1
    assert bob_after["token_version"] == 1

    alice_env = json.loads(
        (alice_workspace / ".fake_dsh_env.json").read_text(encoding="utf-8")
    )
    assert alice_env["DEEPSEEK_API_KEY"] == "sk-default-key-one-1234567890"
    with SessionLocal() as db:
        instance = db.scalar(
            select(WorkspaceInstance).where(WorkspaceInstance.user_id == alice.id)
        )
        assert instance.applied_api_key_encrypted is not None
        assert (
            decrypt_secret(supervisor.settings, instance.applied_api_key_encrypted)
            == "sk-default-key-one-1234567890"
        )
        rollback = db.scalar(
            select(LifecycleAudit).where(
                LifecycleAudit.action == "workspace.dsh.rollout_rollback"
            )
        )
        assert rollback is not None
        assert rollback.metadata_json == {
            "target_version": 2,
            "restored_version": 1,
            "ok": True,
        }
        paused = db.scalar(
            select(LifecycleAudit).where(
                LifecycleAudit.action == "workspace.dsh.rollout_paused"
            )
        )
        assert paused is not None
        assert paused.metadata_json == {"target_version": 2, "rolled_back": True}

    # Rollout stays paused so the healthy rolled-back instance is not churned.
    supervisor.tick()
    assert supervisor.snapshot(alice.id)["running_version"] == 1
    assert supervisor.snapshot(alice.id)["token_version"] == 2
    assert supervisor.snapshot(bob.id)["running_version"] == 1

    # Clearing the fault and resuming finishes the rollout for everyone.
    (alice_workspace / "fake_fail_key").unlink()
    snapshots = {item["username"]: item for item in supervisor.resume_rollout()}
    assert snapshots["alice"]["status"] == "running"
    assert snapshots["alice"]["running_version"] == 2
    assert snapshots["bob"]["status"] == "running"
    assert snapshots["bob"]["running_version"] == 2
    for username in ("alice", "bob"):
        env_snapshot = json.loads(
            (workspace_root / username / ".fake_dsh_env.json").read_text(
                encoding="utf-8"
            )
        )
        assert env_snapshot["DEEPSEEK_API_KEY"] == "sk-default-key-two-1234567890"


def test_https_public_url_marks_cookies_secure_and_forwards_proto(
    client, make_user, login, auth_headers, make_supervisor
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    _bind(client, admin_headers, member.id, "https://member.example.com/")
    model = client.put(
        "/api/v1/admin/model-default",
        headers=admin_headers,
        json={
            "api_key": "sk-default-test-key-1234567890",
            "base_url": "https://api.deepseek.com",
            "clear_key": False,
        },
    )
    assert model.status_code == 200, model.text

    supervisor = make_supervisor()
    launch = client.post("/api/v1/workspace/launch", headers=member_headers).json()
    ticket = launch["ticket"]
    assert launch["launch_url"] == f"https://member.example.com/aop-launch?ticket={ticket}"

    gateway_app = create_gateway_app(supervisor)
    with TestClient(gateway_app, base_url="http://member.example.com") as gateway:
        launched = gateway.get(
            f"/aop-launch?ticket={ticket}",
            headers={"Host": "member.example.com"},
            follow_redirects=False,
        )
        assert launched.status_code == 303, launched.text
        cookies = launched.headers.get_list("set-cookie")
        assert len(cookies) == 1
        assert "HttpOnly" in cookies[0]
        assert "Secure" in [part.strip() for part in cookies[0].split(";")]
        assert "SameSite=Strict" in cookies[0]
        assert launched.headers.get("strict-transport-security") == "max-age=31536000"
        cookie_pair = cookies[0].split(";", 1)[0]

        headers = {"Host": "member.example.com", "Cookie": cookie_pair}
        echoed = gateway.get("/echo-headers", headers=headers)
        assert echoed.status_code == 200, echoed.text
        forwarded = echoed.json()
        assert forwarded["host"] == "member.example.com"
        assert forwarded["x-forwarded-proto"] == "https"
        assert forwarded["x-forwarded-host"] == "member.example.com"

        # Upstream Set-Cookie on proxied responses is upgraded to Secure too.
        secured = gateway.get("/set-cookie", headers=headers)
        assert secured.status_code == 200
        extra = secured.headers.get_list("set-cookie")
        assert any("extra_cookie=1" in value and "Secure" in value for value in extra)
        assert secured.headers.get("strict-transport-security") == "max-age=31536000"

    # A plain HTTP binding keeps cookies without Secure for local development.
    alice = make_user(username="alice", role="member")
    alice_headers = auth_headers(login(username="alice"))
    _bind(client, admin_headers, alice.id, "http://alice.localhost:3181/")
    plain = client.post("/api/v1/workspace/launch", headers=alice_headers).json()
    with TestClient(gateway_app, base_url="http://alice.localhost:3181") as gateway:
        launched = gateway.get(
            f"/aop-launch?ticket={plain['ticket']}",
            headers={"Host": "alice.localhost:3181"},
            follow_redirects=False,
        )
        assert launched.status_code == 303, launched.text
        cookies = launched.headers.get_list("set-cookie")
        assert "Secure" not in [part.strip() for part in cookies[0].split(";")]
        assert "strict-transport-security" not in launched.headers


def test_gateway_proxies_websocket_with_public_host_and_cookie(
    client, make_user, login, auth_headers, make_supervisor
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    host = "member.dsh.example.com"
    _bind(client, admin_headers, member.id, f"http://{host}/")

    captured: dict[str, object] = {}

    def handler(connection):
        captured["headers"] = list(connection.request.headers.raw_items())
        captured["path"] = connection.request.path
        connection.send("ready")
        try:
            for message in connection:
                connection.send(f"echo:{message}")
        except Exception:
            pass

    ws_server = ws_serve(handler, "127.0.0.1", 0)
    ws_port = ws_server.socket.getsockname()[1]
    ws_thread = threading.Thread(target=ws_server.serve_forever, daemon=True)
    ws_thread.start()
    try:
        supervisor = make_supervisor()
        supervisor.ensure_running = lambda user_id: {"internal_port": ws_port}  # type: ignore[method-assign]
        supervisor.touch = lambda user_id: None  # type: ignore[method-assign]
        gateway_app = create_gateway_app(supervisor)
        with TestClient(gateway_app, base_url=f"http://{host}") as gateway:
            with gateway.websocket_connect(
                "/api/remote.mux?session=7",
                headers={
                    "host": host,
                    "cookie": "dsh-auth=abc123",
                    "origin": f"http://{host}",
                },
            ) as ws:
                assert ws.receive_text() == "ready"
                ws.send_text("hello")
                assert ws.receive_text() == "echo:hello"
                ws.send_text("second")
                assert ws.receive_text() == "echo:second"

            raw_headers = captured["headers"]
            assert isinstance(raw_headers, list)
            host_values = [
                value for name, value in raw_headers if name.lower() == "host"
            ]
            # Exactly one Host header, and it must be the public authority
            # (a duplicated Host breaks DSH's Host/Origin fence).
            assert host_values == [host]
            header_map = {name.lower(): value for name, value in raw_headers}
            assert header_map["cookie"] == "dsh-auth=abc123"
            assert header_map["origin"] == f"http://{host}"
            assert captured["path"] == "/api/remote.mux?session=7"

            # Startup tokens and unknown hosts are refused before any upstream dial.
            for path, headers in (
                ("/api/remote.mux?token=secret", {"host": host}),
                ("/api/remote.mux", {"host": "unknown.example.com"}),
            ):
                with pytest.raises(WebSocketDisconnect) as excinfo:
                    with gateway.websocket_connect(path, headers=headers) as ws:
                        ws.receive_text()
                assert excinfo.value.code == 1008
    finally:
        ws_server.shutdown()
        ws_thread.join(timeout=5)


def test_supervisor_restores_role_sessions_and_marks_orphans(
    client, make_user, login, auth_headers, make_supervisor
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    _bind(client, admin_headers, member.id, "http://localhost:3188/")
    with SessionLocal() as db:
        user = db.get(User, member.id)
        project = Project(owner_id=user.id, name="P1")
        db.add(project)
        db.flush()
        active_role = Role(owner_id=user.id, name="R-active", active=True)
        inactive_role = Role(owner_id=user.id, name="R-inactive", active=False)
        unbound_role = Role(owner_id=user.id, name="R-unbound", active=False)
        db.add_all([active_role, inactive_role, unbound_role])
        db.flush()
        db.add(RoleProjectBinding(role_id=active_role.id, project_id=project.id, access="read"))
        db.add(
            RoleProjectBinding(role_id=inactive_role.id, project_id=project.id, access="read")
        )
        db.add_all(
            [
                RoleSession(
                    owner_id=user.id,
                    role_id=active_role.id,
                    project_id=project.id,
                    session_id="s-active",
                    title="active",
                ),
                RoleSession(
                    owner_id=user.id,
                    role_id=inactive_role.id,
                    project_id=project.id,
                    session_id="s-inactive",
                    title="inactive",
                ),
                RoleSession(
                    owner_id=user.id,
                    role_id=unbound_role.id,
                    project_id=project.id,
                    session_id="s-unbound",
                    title="unbound",
                ),
            ]
        )
        db.commit()

    supervisor = make_supervisor()
    snapshot = supervisor.start_instance(member.id, manual=True)
    assert snapshot["role_sessions_restored"] == 1
    with SessionLocal() as db:
        sessions = {
            row.session_id: row for row in db.scalars(select(RoleSession))
        }
        assert sessions["s-active"].status == "active"
        assert sessions["s-active"].restored_at is not None
        assert sessions["s-inactive"].status == "orphaned"
        assert sessions["s-inactive"].restored_at is not None
        assert sessions["s-unbound"].status == "orphaned"
        started = db.scalar(
            select(LifecycleAudit).where(LifecycleAudit.action == "workspace.dsh.started")
        )
        assert started.metadata_json["role_sessions_restored"] == 1
        assert started.metadata_json["role_sessions_orphaned"] == 2


def test_supervisor_log_rotation_and_idle_stop(
    client, make_user, login, auth_headers, make_supervisor
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    _bind(client, admin_headers, member.id, "http://localhost:3189/")
    supervisor = make_supervisor(dsh_log_max_bytes=80, dsh_log_backups=2, dsh_idle_seconds=1)
    log_dir = Path(supervisor.settings.dsh_log_dir) / "member"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "dsh.log"
    log_path.write_text("old log line\n" * 20, encoding="utf-8")
    supervisor.start_instance(member.id, manual=True)
    assert (log_dir / "dsh.log.1").is_file()
    assert "old log line" in (log_dir / "dsh.log.1").read_text(encoding="utf-8")
    current = log_path.read_text(encoding="utf-8")
    assert "token=***" in current
    assert "dsh web:" in current

    supervisor._last_activity[member.id] = time.monotonic() - 10
    supervisor.tick()
    stopped = supervisor.snapshot(member.id)
    assert stopped["status"] == "stopped"
    assert stopped["desired_state"] == "stopped"
    assert stopped["healthy"] is False

    restarted = supervisor.ensure_running(member.id)
    assert restarted["status"] == "running"
    assert restarted["token_version"] == 2


def test_admin_dsh_status_hides_secrets_and_requires_admin(
    client, make_user, login, auth_headers
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    _bind(
        client,
        admin_headers,
        member.id,
        "https://member.dsh.example.com/?token=admin-bound-secret",
    )
    forbidden = client.get("/api/v1/admin/dsh/instances", headers=member_headers)
    assert forbidden.status_code == 403
    listed = client.get("/api/v1/admin/dsh/instances", headers=admin_headers)
    assert listed.status_code == 200, listed.text
    items = listed.json()
    assert len(items) == 1
    item = items[0]
    assert item["user_id"] == member.id
    assert item["username"] == "member"
    assert item["public_url"] == "https://member.dsh.example.com/"
    assert item["status"] == "stopped"
    assert item["healthy"] is False
    serialized = json.dumps(item)
    assert "admin-bound-secret" not in serialized
    assert "token_encrypted" not in serialized
    assert "set-cookie" not in serialized.lower()

    missing = client.post(
        "/api/v1/admin/dsh/instances/00000000-0000-0000-0000-000000000000/restart",
        headers=admin_headers,
    )
    assert missing.status_code == 404
    stopped = client.post(
        f"/api/v1/admin/dsh/instances/{member.id}/stop", headers=admin_headers
    )
    assert stopped.status_code == 200
    assert stopped.json()["status"] == "stopped"


def test_migration_moves_legacy_user_token_into_encrypted_store(tmp_path):
    server_dir = Path(__file__).resolve().parent.parent
    db_path = tmp_path / "migration.db"
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("HUB_"):
            env.pop(key)
    env.update(
        {
            "HUB_JWT_SECRET": "migration-jwt-secret-with-at-least-32-characters",
            "HUB_CREDENTIAL_ENCRYPTION_KEY": "migration-encryption-key-at-least-32-characters",
            "HUB_DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
        }
    )

    def run_alembic(target: str) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "-c", str(server_dir / "alembic.ini"), "upgrade", target],
            cwd=server_dir,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    run_alembic("e1f2a3b4c5d6")
    conn = sqlite3.connect(db_path)
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(users)")]
        values = {name: None for name in columns}
        values.update(
            {
                "id": "legacy-user",
                "username": "legacy",
                "display_name": "Legacy",
                "password_hash": "not-a-real-hash",
                "role": "member",
                "account_state": "active",
                "is_active": 1,
                "token_version": 0,
                "dsh_web_url": "https://legacy.dsh.example.com/ui/?token=legacy-secret-token",
                "created_at": "2026-01-01 00:00:00.000000",
            }
        )
        names = [name for name in values if values[name] is not None]
        conn.execute(
            f"INSERT INTO users ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})",
            [values[name] for name in names],
        )
        conn.commit()
    finally:
        conn.close()

    run_alembic("head")
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT dsh_web_url FROM users WHERE id = 'legacy-user'"
        ).fetchall()
        assert rows == [("https://legacy.dsh.example.com/",)]
        instance = conn.execute(
            "SELECT slug, public_url, host, token_encrypted, status FROM workspace_instances "
            "WHERE user_id = 'legacy-user'"
        ).fetchone()
        assert instance is not None
        slug, public_url, host, token_encrypted, status = instance
        assert slug == "legacy"
        assert public_url == "https://legacy.dsh.example.com/"
        assert host == "legacy.dsh.example.com"
        assert status == "stopped"
        assert token_encrypted and "legacy-secret-token" not in token_encrypted
        derived = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"assistant-orchestration-plane/workspace-secret/v1",
            info=b"fernet",
        ).derive(b"migration-encryption-key-at-least-32-characters")
        plaintext = Fernet(base64.urlsafe_b64encode(derived)).decrypt(
            token_encrypted.encode("ascii")
        )
        assert plaintext.decode("utf-8") == "legacy-secret-token"
        model_cols = [row[1] for row in conn.execute("PRAGMA table_info(model_defaults)")]
        role_cols = [row[1] for row in conn.execute("PRAGMA table_info(role_sessions)")]
        assert "version" in model_cols
        assert "restored_at" in role_cols
    finally:
        conn.close()


def test_port_direct_gateway_is_bound_to_one_workspace_host(
    client, make_user, login, auth_headers, make_supervisor
):
    admin, member, admin_headers, member_headers = _create_members(
        client, make_user, login, auth_headers
    )
    _bind(client, admin_headers, member.id, "http://100.64.0.5:4100/")
    model = client.put(
        "/api/v1/admin/model-default",
        headers=admin_headers,
        json={
            "api_key": "sk-default-test-key-1234567890",
            "base_url": "https://api.deepseek.com",
            "clear_key": False,
        },
    )
    assert model.status_code == 200, model.text

    supervisor = make_supervisor()
    launch = client.post("/api/v1/workspace/launch", headers=member_headers).json()
    ticket = launch["ticket"]
    assert launch["launch_url"] == f"http://100.64.0.5:4100/aop-launch?ticket={ticket}"

    with SessionLocal() as db:
        instance = db.scalar(
            select(WorkspaceInstance).where(WorkspaceInstance.user_id == member.id)
        )
    bound_app = create_gateway_app(supervisor, workspace_id=instance.id)
    with TestClient(bound_app, base_url="http://100.64.0.5:4100") as gateway:
        # A different Host on this port is still rejected.
        wrong = gateway.get(
            f"/aop-launch?ticket={ticket}",
            headers={"host": "100.64.0.5:4101"},
            follow_redirects=False,
        )
        assert wrong.status_code == 404

        launched = gateway.get(
            f"/aop-launch?ticket={ticket}", follow_redirects=False
        )
        assert launched.status_code == 303, launched.text
        assert launched.headers["location"] == "/"
        cookie = launched.headers.get_list("set-cookie")[0].split(";", 1)[0]
        assert cookie.startswith("fake_dsh_session=")

        page = gateway.get("/", headers={"Cookie": cookie})
        assert page.status_code == 200
        assert page.text == "hello:/?"
        supervisor.shutdown()
