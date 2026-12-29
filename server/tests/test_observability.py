from __future__ import annotations

import json
import logging

from fastapi.testclient import TestClient

from hub.observability import JsonLogFormatter
from hub.rate_limit import reset_rate_limiters
from hub.workspace_gateway import create_gateway_app


class _CaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def _capture_access_log():
    logger = logging.getLogger("aop.access")
    handler = _CaptureHandler()
    logger.addHandler(handler)
    return handler, lambda: logger.removeHandler(handler)


def test_request_id_header_is_echoed_or_generated(client):
    echoed = client.get("/readyz", headers={"X-Request-ID": "req-abc-12345678"})
    assert echoed.status_code == 200
    assert echoed.headers["x-request-id"] == "req-abc-12345678"

    generated = client.get("/readyz")
    assert len(generated.headers["x-request-id"]) == 32

    rejected = client.get("/readyz", headers={"X-Request-ID": "bad id with spaces"})
    assert rejected.headers["x-request-id"] != "bad id with spaces"
    assert len(rejected.headers["x-request-id"]) == 32


def test_access_log_emits_one_json_line_per_request(client):
    handler, detach = _capture_access_log()
    try:
        response = client.get("/readyz")
    finally:
        detach()
    assert response.status_code == 200
    payloads = [
        json.loads(JsonLogFormatter().format(record)) for record in handler.records
    ]
    ours = [p for p in payloads if p.get("path") == "/readyz"]
    assert len(ours) == 1
    line = ours[0]
    assert line["event"] == "http.request"
    assert line["level"] == "INFO"
    assert line["method"] == "GET"
    assert line["status"] == 200
    assert line["request_id"] == response.headers["x-request-id"]
    assert isinstance(line["duration_ms"], float)
    assert line["client_ip"] == "testclient"
    assert line["host"] == "testserver"
    assert "query" not in line


def test_login_locks_account_after_repeated_failures(client, make_user):
    make_user("alice", "correct-horse-123")
    for _ in range(5):
        failed = client.post(
            "/api/v1/auth/login", json={"username": "alice", "password": "wrong-password"}
        )
        assert failed.status_code == 401
    blocked = client.post(
        "/api/v1/auth/login", json={"username": "alice", "password": "correct-horse-123"}
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    # A different account is not blocked by alice's failures.
    other = client.post(
        "/api/v1/auth/login", json={"username": "bob", "password": "whatever-password"}
    )
    assert other.status_code == 401


def test_login_success_clears_failure_counter(client, make_user):
    make_user("alice", "correct-horse-123")
    for _ in range(4):
        assert (
            client.post(
                "/api/v1/auth/login", json={"username": "alice", "password": "wrong-password"}
            ).status_code
            == 401
        )
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": "alice", "password": "correct-horse-123"}
        ).status_code
        == 200
    )
    for _ in range(4):
        assert (
            client.post(
                "/api/v1/auth/login", json={"username": "alice", "password": "wrong-password"}
            ).status_code
            == 401
        )
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": "alice", "password": "correct-horse-123"}
        ).status_code
        == 200
    )


def test_login_ip_failures_block_across_usernames(client, make_user):
    make_user("alice", "correct-horse-123")
    attacker = {"X-Forwarded-For": "203.0.113.7"}
    for index in range(20):
        response = client.post(
            "/api/v1/auth/login",
            json={"username": f"ghost{index}", "password": "wrong-password"},
            headers=attacker,
        )
        assert response.status_code == 401
    blocked = client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "correct-horse-123"},
        headers=attacker,
    )
    assert blocked.status_code == 429
    # Another client address is unaffected.
    allowed = client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "correct-horse-123"},
        headers={"X-Forwarded-For": "203.0.113.8"},
    )
    assert allowed.status_code == 200


def test_forgot_password_rate_limited_per_ip(client, make_user):
    make_user()
    headers = {"X-Forwarded-For": "203.0.113.9"}
    for _ in range(5):
        response = client.post(
            "/api/v1/auth/password/forgot",
            json={"email": "nobody@example.com"},
            headers=headers,
        )
        assert response.status_code == 202
    blocked = client.post(
        "/api/v1/auth/password/forgot", json={"email": "nobody@example.com"}, headers=headers
    )
    assert blocked.status_code == 429


def test_rate_limit_can_be_disabled(client, make_user, monkeypatch):
    make_user("alice", "correct-horse-123")
    from hub.config import get_settings

    monkeypatch.setattr(get_settings(), "rate_limit_enabled", False)
    for _ in range(8):
        assert (
            client.post(
                "/api/v1/auth/login", json={"username": "alice", "password": "wrong-password"}
            ).status_code
            == 401
        )
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": "alice", "password": "correct-horse-123"}
        ).status_code
        == 200
    )


def test_gateway_launch_rate_limited_and_has_request_id():
    reset_rate_limiters()
    gateway_app = create_gateway_app()
    attacker = {"X-Forwarded-For": "203.0.113.20"}
    with TestClient(gateway_app, base_url="http://alice.localhost:3080") as gateway:
        for _ in range(60):
            response = gateway.get("/aop-launch?ticket=not-a-real-ticket", headers=attacker)
            assert response.status_code == 401
            assert len(response.headers["x-request-id"]) == 32
        blocked = gateway.get("/aop-launch?ticket=not-a-real-ticket", headers=attacker)
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) >= 1
        assert blocked.headers["cache-control"] == "no-store"
        other = gateway.get(
            "/aop-launch?ticket=not-a-real-ticket",
            headers={"X-Forwarded-For": "203.0.113.21"},
        )
        assert other.status_code == 401
